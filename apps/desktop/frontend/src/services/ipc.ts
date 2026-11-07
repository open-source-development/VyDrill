/**
 * Typed client for the VyDrill engine.
 *
 * The frontend never talks to the engine directly. It sends allowlisted
 * commands to the **desktop bridge** — a loopback-only HTTP service that the
 * Python shell runs next to the user interface — and receives job events over
 * a server-sent-event stream.
 *
 * Three transports are supported:
 *
 * * `bridge` — the real desktop application (the bridge answers `/api/v1/health`).
 * * `mock`   — the interface running in a plain browser during development.
 *
 * The command names and payload shapes are identical in every transport, so
 * the screens never need to know which one is in use.
 */

import type {
  AppStatus,
  Job,
  JobConfig,
  JobEvent,
  JobPriority,
  JobState,
  LibraryItem,
  MediaInfo,
  MediaProbeResult,
  PlaylistInfo,
  Profile,
  ProtocolError,
  Settings,
  ValidationResult,
  AudioFormatSpec,
  AdapterCapabilities,
  VideoContainerSpec,
  VideoCodecSpec,
  AudioCodecSpec,
} from "@/types";

/** Commands the frontend is allowed to invoke. Mirrors the engine allowlist. */
export type Command =
  | "ping"
  | "app.get_status"
  | "source.validate_url"
  | "source.list"
  | "source.discover"
  | "job.create"
  | "job.list"
  | "job.get"
  | "job.pause"
  | "job.resume"
  | "job.cancel"
  | "job.retry"
  | "playlist.discover"
  | "playlist.enqueue"
  | "media.probe"
  | "media.convert"
  | "dialog.select_directory"
  | "dialog.select_file"
  | "platform.reveal"
  | "library.search"
  | "library.remove"
  | "history.clear"
  | "settings.get"
  | "settings.update"
  | "profiles.list"
  | "diagnostics.export"
  | "diagnostics.health"
  | "diagnostics.fetch_binaries"
  | "capabilities.get";

export class IpcError extends Error {
  readonly code: string;
  readonly retryable: boolean;
  readonly details: Record<string, unknown>;
  readonly correlationId?: string;

  constructor(error: ProtocolError) {
    super(error.message);
    this.name = "IpcError";
    this.code = error.code;
    this.retryable = error.retryable;
    this.details = error.details ?? {};
    this.correlationId = error.correlation_id;
  }
}

/** Header that carries the bridge session token. */
const TOKEN_HEADER = "X-VyDrill-Token";
/** Query parameter used when the session token has to travel in the URL. */
const TOKEN_PARAM = "token";
/** Where the session token is kept for the lifetime of the window. */
const TOKEN_STORAGE_KEY = "vydrill.bridge.token";

export type Transport = "bridge" | "mock";

type Listener = (event: JobEvent) => void;

/** Read the bridge session token from the URL or from session storage. */
function readToken(): string | null {
  if (typeof window === "undefined") return null;

  try {
    const stored = window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
    if (stored) return stored;
  } catch {
    // Session storage can be unavailable in private browsing modes.
  }

  const params = new URLSearchParams(window.location.search);
  const fromQuery = params.get(TOKEN_PARAM);
  if (fromQuery) {
    try {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, fromQuery);
    } catch {
      // Keep the token in memory only.
    }
    // Keep the token out of the address bar and the session history.
    params.delete(TOKEN_PARAM);
    const query = params.toString();
    window.history.replaceState(
      {},
      "",
      `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash}`,
    );
    return fromQuery;
  }
  return null;
}

class IpcClient {
  private listeners = new Set<Listener>();
  private transport: Promise<Transport> | null = null;
  private token: string | null | undefined;
  private eventSource: EventSource | null = null;

  /** Resolve (once) which transport this window should use. */
  private resolveTransport(): Promise<Transport> {
    if (!this.transport) {
      this.transport = this.detectTransport();
    }
    return this.transport;
  }

  private async detectTransport(): Promise<Transport> {
    if (typeof window === "undefined") return "mock";

    const { protocol, hostname } = window.location;
    const isLocal =
      protocol === "http:" || protocol === "https:" ? true : hostname === "localhost";
    if (!isLocal) return "mock";

    try {
      const response = await fetch("/api/v1/health", {
        headers: { Accept: "application/json" },
      });
      if (response.ok) return "bridge";
    } catch {
      // No bridge on this origin — the UI is running standalone.
    }
    return "mock";
  }

  /** The session token used by the bridge transport. */
  private getToken(): string | null {
    if (this.token === undefined) {
      this.token = readToken();
    }
    return this.token;
  }

  /** Invoke an allowlisted command and return its typed payload. */
  async invoke<T>(command: Command, payload: Record<string, unknown> = {}): Promise<T> {
    const transport = await this.resolveTransport();
    if (transport === "bridge") {
      return this.bridgeInvoke<T>(command, payload);
    }
    return mockInvoke<T>(command, payload);
  }

  private async bridgeInvoke<T>(
    command: Command,
    payload: Record<string, unknown>,
  ): Promise<T> {
    const token = this.getToken();
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      Accept: "application/json",
    };
    if (token) headers[TOKEN_HEADER] = token;

    let response: Response;
    try {
      response = await fetch(`/api/v1/${command}`, {
        method: "POST",
        headers,
        body: JSON.stringify(payload),
      });
    } catch {
      throw new IpcError({
        code: "BRIDGE_UNREACHABLE",
        message: "The VyDrill service is not responding. Restart the application.",
        retryable: true,
      });
    }

    let body: {
      ok?: boolean;
      payload?: T;
      error?: ProtocolError;
    };
    try {
      body = await response.json();
    } catch {
      throw new IpcError({
        code: "BRIDGE_INVALID_RESPONSE",
        message: "The VyDrill service returned an unreadable response.",
        retryable: false,
      });
    }

    if (!response.ok) {
      throw new IpcError(
        body.error ?? {
          code: "BRIDGE_ERROR",
          message: `The VyDrill service returned HTTP ${response.status}.`,
          retryable: false,
        },
      );
    }
    if (body.ok === false) {
      throw new IpcError(
        body.error ?? {
          code: "ENGINE_ERROR",
          message: "The engine reported an unspecified error.",
          retryable: false,
        },
      );
    }
    return body.payload as T;
  }

  /** Subscribe to job events pushed from the engine. */
  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);

    void this.resolveTransport().then((transport) => {
      if (transport === "bridge") {
        this.connectEventStream();
      } else {
        mockSubscribe(listener);
      }
    });

    return () => {
      this.listeners.delete(listener);
    };
  }

  /** Open the server-sent-event stream (once). */
  private connectEventStream(): void {
    if (this.eventSource) return;

    const token = this.getToken();
    const query = token ? `?${TOKEN_PARAM}=${encodeURIComponent(token)}` : "";
    const source = new EventSource(`/api/v1/events${query}`);
    this.eventSource = source;

    source.onmessage = (event) => {
      try {
        const parsed = JSON.parse(event.data) as JobEvent;
        this.dispatch(parsed);
      } catch (error) {
        console.error("Could not read a job event", error);
      }
    };
    source.onerror = () => {
      // The browser reconnects automatically; nothing to do here.
    };
  }

  private dispatch(event: JobEvent) {
    this.listeners.forEach((listener) => {
      try {
        listener(event);
      } catch (error) {
        console.error("Job event listener failed", error);
      }
    });
  }
}

export const ipc = new IpcClient();

/** True when the interface is connected to a real VyDrill backend. */
export function isDesktop(): boolean {
  return (
    typeof window !== "undefined" &&
    (window.location.protocol === "http:" || window.location.protocol === "https:")
  );
}

// -- Typed command helpers --------------------------------------------------

export interface FormatCatalogue {
  audio_formats: Record<string, AudioFormatSpec>;
  video_containers: VideoContainerSpec[];
  video_codecs: VideoCodecSpec[];
  audio_codecs: AudioCodecSpec[];
}

export const api = {
  status: () => ipc.invoke<AppStatus>("app.get_status"),

  listSources: () =>
    ipc.invoke<{
      adapters: AdapterCapabilities[];
      audio_formats: Record<string, AudioFormatSpec>;
      video_containers: VideoContainerSpec[];
    }>("source.list"),

  validateUrl: (url: string) => ipc.invoke<ValidationResult>("source.validate_url", { url }),

  discover: (url: string) =>
    ipc.invoke<{ kind: "media" | "playlist"; media?: MediaInfo; playlist?: PlaylistInfo }>(
      "source.discover",
      { url },
    ),

  discoverPlaylist: (url: string) =>
    ipc.invoke<{ playlist: PlaylistInfo }>("playlist.discover", { url }),

  createJob: (
    config: JobConfig,
    options?: { profile?: string; priority?: JobPriority; title?: string },
  ) => ipc.invoke<{ job_id: string; job: Job }>("job.create", { config, ...options }),

  enqueuePlaylist: (
    url: string,
    config: JobConfig,
    selected: string[],
    options?: { profile?: string; priority?: JobPriority },
  ) =>
    ipc.invoke<{ parent_job_id: string; job_ids: string[]; total: number }>("playlist.enqueue", {
      url,
      config,
      selected,
      ...options,
    }),

  listJobs: (options?: { states?: JobState[]; parent_job_id?: string; limit?: number }) =>
    ipc.invoke<{ jobs: Job[]; total: number }>("job.list", options ?? {}),

  getJob: (jobId: string) =>
    ipc.invoke<{ job: Job; outputs: unknown[]; events: unknown[] }>("job.get", { job_id: jobId }),

  pauseJob: (jobId: string) => ipc.invoke<{ ok: boolean }>("job.pause", { job_id: jobId }),
  resumeJob: (jobId: string) => ipc.invoke<{ ok: boolean }>("job.resume", { job_id: jobId }),
  cancelJob: (jobId: string) => ipc.invoke<{ ok: boolean }>("job.cancel", { job_id: jobId }),
  retryJob: (jobId: string) => ipc.invoke<{ ok: boolean; job: Job }>("job.retry", { job_id: jobId }),

  probe: (path: string) => ipc.invoke<{ probe: MediaProbeResult }>("media.probe", { path }),

  convert: (path: string, config: JobConfig) =>
    ipc.invoke<{ job_id: string; job: Job }>("media.convert", { path, config }),

  selectDirectory: (title = "Choose a folder") =>
    ipc.invoke<{ path: string | null; cancelled: boolean }>("dialog.select_directory", { title }),

  selectFile: (title = "Choose a file", kind = "media") =>
    ipc.invoke<{ path: string | null; cancelled: boolean }>("dialog.select_file", { title, kind }),

  reveal: (path: string) => ipc.invoke<{ ok: boolean }>("platform.reveal", { path }),

  searchLibrary: (query = "") => ipc.invoke<{ items: LibraryItem[] }>("library.search", { query }),

  removeFromLibrary: (libraryId: string) =>
    ipc.invoke<{ ok: boolean }>("library.remove", { library_id: libraryId }),

  clearHistory: () => ipc.invoke<{ ok: boolean; removed: number }>("history.clear"),

  getSettings: () => ipc.invoke<{ settings: Settings }>("settings.get"),

  updateSettings: (settings: Partial<Settings>) =>
    ipc.invoke<{ settings: Settings }>("settings.update", { settings }),

  listProfiles: () => ipc.invoke<{ profiles: Profile[] }>("profiles.list"),

  capabilities: (refresh = false) =>
    ipc.invoke<FormatCatalogue & { capabilities: AppStatus["capabilities"] }>(
      "capabilities.get",
      { refresh },
    ),

  exportDiagnostics: (path?: string) =>
    ipc.invoke<{ path: string }>("diagnostics.export", { path }),

  fetchBinaries: () =>
    ipc.invoke<{ ok: boolean; platform: string | null; health: AppStatus["binaries"] }>(
      "diagnostics.fetch_binaries",
    ),

  health: () =>
    ipc.invoke<{
      binaries: AppStatus["binaries"];
      capabilities: AppStatus["capabilities"];
      database_healthy: boolean;
      schema_version: number;
    }>("diagnostics.health"),
};

// -- Browser mock backend ---------------------------------------------------

/**
 * A mock backend used only when the UI runs outside the desktop shell. It
 * lets the interface be developed and reviewed in a browser without the
 * Python engine.
 */
const mockJobs = new Map<string, Job>();
const mockListeners = new Set<Listener>();
let mockCounter = 0;

function mockEmit(type: string, payload: Record<string, unknown>) {
  mockListeners.forEach((listener) => listener({ type, payload } as JobEvent));
}

function mockSubscribe(listener: Listener) {
  mockListeners.add(listener);
}

function mockJob(partial: Partial<Job>): Job {
  mockCounter += 1;
  const now = Date.now() / 1000;
  return {
    id: `mock-${mockCounter}`,
    state: "QUEUED",
    priority: "NORMAL",
    config: null,
    item_id: null,
    parent_job_id: null,
    source_key: null,
    title: null,
    attempt_no: 0,
    percent: 0,
    speed: null,
    eta: null,
    error_code: null,
    error_message: null,
    created_at: now,
    updated_at: now,
    ...partial,
  };
}

async function mockInvoke<T>(command: Command, payload: Record<string, unknown>): Promise<T> {
  await new Promise((resolve) => setTimeout(resolve, 120));

  switch (command) {
    case "ping":
      return { pong: true } as T;

    case "app.get_status":
      return {
        app_name: "VyDrill",
        tagline: "From Stream to Storage",
        version: "1.0.0",
        protocol_version: 1,
        platform: {
          os: "browser",
          arch: "browser",
          python: "-",
          system: "Browser",
          release: "-",
          frozen: false,
        },
        paths: {
          data_root: "(browser preview)",
          config_root: "(browser preview)",
          database: "(browser preview)",
          downloads: "(browser preview)",
          logs: "(browser preview)",
          temp: "(browser preview)",
          portable: false,
        },
        binaries: { healthy: false, target: "browser", binaries: [] },
        javascript: {
          available: false,
          name: null,
          path: null,
          version: null,
          error: "No JavaScript runtime is available in browser preview mode.",
        },
        capabilities: {
          available: false,
          version: null,
          configuration: null,
          error: "FFmpeg is not available in browser preview mode.",
          encoders: [],
          muxers: [],
          filters: [],
          counts: { encoders: 0, decoders: 0, muxers: 0, demuxers: 0, filters: 0 },
        },
        queue: { counts: {}, pending: mockJobs.size },
        database: { schema_version: 3, path: "(browser preview)", healthy: true },
        sources: [],
        uptime_seconds: 0,
      } as T;

    case "source.list":
      return {
        adapters: [
          {
            key: "youtube",
            display_name: "YouTube",
            hosts: ["youtube.com"],
            policy_url: "https://www.youtube.com/static?template=terms",
            supports_playlists: true,
            supports_pause: true,
            supports_resume: true,
            supports_subtitles: true,
            supports_thumbnails: true,
            supports_metadata_edit: true,
            max_concurrent: 2,
          },
          {
            key: "generic",
            display_name: "Any supported site",
            hosts: [],
            policy_url: "https://github.com/yt-dlp/yt-dlp",
            supports_playlists: true,
            supports_pause: true,
            supports_resume: true,
            supports_subtitles: true,
            supports_thumbnails: true,
            supports_metadata_edit: true,
            max_concurrent: 2,
          },
        ],
        audio_formats: {},
        video_containers: [],
      } as T;

    case "source.validate_url":
      return {
        valid: true,
        reason: null,
        adapter_key: "generic",
        adapter_name: "Any supported site",
      } as T;

    case "job.create": {
      const config = payload.config as JobConfig | undefined;
      const job = mockJob({
        title: (payload.title as string | undefined) ?? config?.url ?? "Mock job",
        state: "QUEUED",
      });
      mockJobs.set(job.id, job);
      mockEmit("job.created", { job_id: job.id, title: job.title });
      setTimeout(() => {
        mockEmit("job.progress", { job_id: job.id, percent: 100, phase: "completed" });
        mockEmit("job.completed", { job_id: job.id, path: "/tmp/mock.mp4" });
      }, 500);
      return { job_id: job.id, job } as T;
    }

    case "job.list": {
      const jobs = Array.from(mockJobs.values());
      return { jobs, total: jobs.length } as T;
    }

    case "job.get": {
      const job = mockJobs.get(String(payload.job_id ?? ""));
      return { job, outputs: [], events: [] } as T;
    }

    case "job.pause":
    case "job.resume":
    case "job.cancel":
    case "job.retry": {
      const job = mockJobs.get(String(payload.job_id ?? ""));
      return { ok: true, job } as T;
    }

    case "library.search":
      return { items: [] } as T;

    case "library.remove":
    case "history.clear":
      return { ok: true, removed: 0 } as T;

    case "settings.get":
      return {
        settings: {
          theme: "system",
          output_dir: "",
          download_concurrency: 2,
          transcode_concurrency: 1,
          filename_template: "{title}.{ext}",
          collision_policy: "ask",
          notifications: true,
          confirm_before_delete: true,
          bandwidth_limit: null,
          user_ffmpeg_path: null,
          user_ffprobe_path: null,
          user_javascript_path: null,
          proxy: null,
          cookies_from_browser: null,
          embed_metadata: true,
          embed_thumbnail: false,
          write_subtitles: false,
          subtitle_languages: [],
          telemetry: false,
        },
      } as T;

    case "settings.update":
      return { settings: payload.settings } as T;

    case "profiles.list":
      return { profiles: [] } as T;

    case "capabilities.get":
      return {
        capabilities: {
          available: false,
          version: null,
          configuration: null,
          error: "FFmpeg is not available in browser preview mode.",
          encoders: [],
          muxers: [],
          filters: [],
          counts: { encoders: 0, decoders: 0, muxers: 0, demuxers: 0, filters: 0 },
        },
        audio_formats: {},
        video_containers: [],
        video_codecs: [],
        audio_codecs: [],
      } as T;

    case "diagnostics.health":
      return {
        binaries: { healthy: false, target: "browser", binaries: [] },
        javascript: {
          available: false,
          name: null,
          path: null,
          version: null,
          error: "No JavaScript runtime is available in browser preview mode.",
        },
        capabilities: {
          available: false,
          version: null,
          configuration: null,
          error: "FFmpeg is not available in browser preview mode.",
          encoders: [],
          muxers: [],
          filters: [],
          counts: { encoders: 0, decoders: 0, muxers: 0, demuxers: 0, filters: 0 },
        },
        database_healthy: true,
        schema_version: 3,
      } as T;

    default:
      throw new IpcError({
        code: "COMMAND_NOT_ALLOWED",
        message: `Command '${command}' is not available in browser preview mode.`,
        retryable: false,
      });
  }
}

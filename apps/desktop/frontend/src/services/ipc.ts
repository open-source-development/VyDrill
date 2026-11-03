/**
 * Typed IPC client for the VyDrill desktop host.
 *
 * The frontend never talks to the Python engine directly. It calls allowlisted
 * Tauri commands, and the Rust host relays each one to the sidecar over the
 * versioned NDJSON protocol.
 *
 * When running in a plain browser (`npm run dev` without Tauri), a mock
 * backend is used so the UI can be developed and reviewed without building
 * the native shell.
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
  | "library.search"
  | "library.remove"
  | "settings.get"
  | "settings.update"
  | "profiles.list"
  | "diagnostics.export"
  | "diagnostics.health"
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

/** True when the app is running inside the Tauri desktop shell. */
export function isDesktop(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

type Listener = (event: JobEvent) => void;

class IpcClient {
  private listeners = new Set<Listener>();

  /** Invoke an allowlisted command and return its typed payload. */
  async invoke<T>(command: Command, payload: Record<string, unknown> = {}): Promise<T> {
    if (isDesktop()) {
      const { invoke } = await import("@tauri-apps/api/core");
      const { listen } = await import("@tauri-apps/api/event");
      void listen; // Events are wired up separately in subscribe().

      return invoke<T>("vydrill_request", {
        command,
        payload,
      }) as Promise<T>;
    }
    return mockInvoke<T>(command, payload);
  }

  /** Subscribe to job events pushed from the engine. */
  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);

    if (isDesktop()) {
      void (async () => {
        const { listen } = await import("@tauri-apps/api/event");
        await listen<JobEvent>("vydrill://event", (event) => {
          this.dispatch(event.payload);
        });
      })();
    } else {
      mockSubscribe(listener);
    }

    return () => {
      this.listeners.delete(listener);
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

// -- Typed command helpers --------------------------------------------------

export const api = {
  status: () => ipc.invoke<AppStatus>("app.get_status"),

  listSources: () =>
    ipc.invoke<{
      adapters: AdapterCapabilities[];
      audio_formats: Record<string, AudioFormatSpec>;
      video_containers: string[];
    }>("source.list"),

  validateUrl: (url: string) => ipc.invoke<ValidationResult>("source.validate_url", { url }),

  discover: (url: string) =>
    ipc.invoke<{ kind: "media" | "playlist"; media?: MediaInfo; playlist?: PlaylistInfo }>(
      "source.discover",
      { url },
    ),

  discoverPlaylist: (url: string) =>
    ipc.invoke<{ playlist: PlaylistInfo }>("playlist.discover", { url }),

  createJob: (config: JobConfig, options?: { profile?: string; priority?: JobPriority; title?: string }) =>
    ipc.invoke<{ job_id: string; job: Job }>("job.create", { config, ...options }),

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

  searchLibrary: (query = "") => ipc.invoke<{ items: LibraryItem[] }>("library.search", { query }),

  removeFromLibrary: (libraryId: string) =>
    ipc.invoke<{ ok: boolean }>("library.remove", { library_id: libraryId }),

  getSettings: () => ipc.invoke<{ settings: Settings }>("settings.get"),

  updateSettings: (settings: Partial<Settings>) =>
    ipc.invoke<{ settings: Settings }>("settings.update", { settings }),

  listProfiles: () => ipc.invoke<{ profiles: Profile[] }>("profiles.list"),

  capabilities: (refresh = false) =>
    ipc.invoke<{
      capabilities: AppStatus["capabilities"];
      audio_formats: Record<string, AudioFormatSpec>;
      video_containers: string[];
    }>("capabilities.get", { refresh }),

  exportDiagnostics: (path?: string) => ipc.invoke<{ path: string }>("diagnostics.export", { path }),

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
 * A mock backend used only when the UI runs outside the Tauri shell. It lets
 * the interface be developed and reviewed in a browser without the Rust host.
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
        version: "0.1.0",
        protocol_version: 1,
        platform: {
          os: "browser",
          arch: "preview",
          python: "n/a",
          system: "n/a",
          release: "n/a",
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
        binaries: {
          healthy: false,
          target: "browser-preview",
          binaries: [
            { name: "ffmpeg", found: false, path: null, version: null, source: "missing", error: "Run inside the desktop app." },
            { name: "ffprobe", found: false, path: null, version: null, source: "missing", error: "Run inside the desktop app." },
          ],
        },
        capabilities: {
          available: false,
          version: null,
          configuration: null,
          error: "Browser preview mode",
          encoders: [],
          muxers: [],
          filters: [],
          counts: { encoders: 0, decoders: 0, muxers: 0, demuxers: 0, filters: 0 },
        },
        queue: {
          counts: {
            QUEUED: mockJobs.size,
            DOWNLOADING: 0,
            PROCESSING: 0,
            PAUSED: 0,
            COMPLETED: 0,
            FAILED: 0,
            CANCELLED: 0,
          } as Record<JobState, number>,
          pending: 0,
        },
        database: { schema_version: 0, path: "(browser preview)", healthy: true },
        sources: [],
        uptime_seconds: 0,
      } as T;

    case "source.list":
      return {
        adapters: [
          {
            key: "youtube",
            display_name: "YouTube",
            hosts: ["youtube.com", "youtu.be"],
            policy_url: "https://www.youtube.com/static?template=terms",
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
        video_containers: ["mp4", "mkv", "webm", "mov", "avi"],
      } as T;

    case "source.validate_url":
      return {
        valid: true,
        reason: null,
        adapter_key: "youtube",
        adapter_name: "YouTube",
      } as T;

    case "job.create": {
      const job = mockJob({ title: (payload.config as JobConfig | undefined)?.url ?? null });
      mockJobs.set(job.id, job);
      // Simulate a short progress run.
      let percent = 0;
      const timer = setInterval(() => {
        percent = Math.min(100, percent + 20);
        mockJobs.set(job.id, { ...job, state: percent >= 100 ? "COMPLETED" : "DOWNLOADING", percent });
        mockEmit("job.progress", { job_id: job.id, percent });
        if (percent >= 100) clearInterval(timer);
      }, 400);
      return { job_id: job.id, job } as T;
    }

    case "job.list":
      return { jobs: Array.from(mockJobs.values()), total: mockJobs.size } as T;

    case "job.get": {
      const job = mockJobs.get(String(payload.job_id));
      if (!job) throw new IpcError({ code: "INPUT_INVALID_OPTION", message: "Job not found.", retryable: false });
      return { job, outputs: [], events: [] } as T;
    }

    case "job.cancel":
    case "job.pause":
    case "job.resume":
    case "job.retry":
    case "library.remove":
      return { ok: true } as T;

    case "settings.get":
      return {
        settings: {
          theme: "system",
          output_dir: "/home/user/Videos/VyDrill",
          download_concurrency: 2,
          transcode_concurrency: 1,
          filename_template: "{title}.{ext}",
          collision_policy: "ask",
          notifications: true,
          confirm_before_delete: true,
          bandwidth_limit: null,
          user_ffmpeg_path: null,
          user_ffprobe_path: null,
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
      return {
        profiles: [
          {
            key: "best",
            name: "Best Available",
            description: "Highest available quality, stream-copied where possible.",
            builtin: true,
            max_height: null,
            audio_only: false,
            container: "mp4",
            audio_format: null,
            audio_bitrate: null,
            prefer_stream_copy: true,
            max_video_bitrate: null,
            embed_thumbnail: false,
            extra: {},
          },
        ],
      } as T;

    case "library.search":
      return { items: [] } as T;

    case "diagnostics.health":
      return {
        binaries: {
          healthy: false,
          target: "browser-preview",
          binaries: [],
        },
        capabilities: {
          available: false,
          version: null,
          configuration: null,
          error: "Browser preview mode",
          encoders: [],
          muxers: [],
          filters: [],
          counts: {},
        },
        database_healthy: true,
        schema_version: 0,
      } as T;

    default:
      throw new IpcError({
        code: "COMMAND_NOT_ALLOWED",
        message: `Command '${command}' is not available in browser preview mode.`,
        retryable: false,
      });
  }
}

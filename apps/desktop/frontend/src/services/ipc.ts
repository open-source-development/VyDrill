/**
 * Typed client for the VyDrill engine.
 *
 * The frontend never talks to the engine directly. It sends allowlisted
 * commands to the **local bridge** — a loopback-only HTTP service that the
 * Python shell runs next to the user interface — and receives job events over
 * a server-sent-event stream.
 *
 * The native window and a normal browser on this machine load this exact
 * production bundle and use the same engine. There is no mock backend, hosted
 * service or separate browser implementation: if the local bridge is not
 * responding, the application reports that shared service as unavailable.
 */

import type {
  AppStatus,
  DeleteResult,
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
  SourceSearchResult,
  StreamSession,
  UpdaterStatus,
  UpdateResult,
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
  | "source.search"
  | "source.discover"
  | "job.create"
  | "job.list"
  | "job.get"
  | "job.pause"
  | "job.resume"
  | "job.cancel"
  | "job.retry"
  | "job.delete"
  | "playlist.discover"
  | "playlist.related"
  | "playlist.enqueue"
  | "media.probe"
  | "media.convert"
  | "dialog.select_directory"
  | "dialog.select_file"
  | "platform.reveal"
  | "platform.share"
  | "platform.native_fullscreen"
  | "platform.native_picture_in_picture"
  | "platform.native_picture_in_picture_status"
  | "platform.media_state"
  | "clipboard.read_text"
  | "clipboard.write_text"
  | "library.search"
  | "library.remove"
  | "library.delete"
  | "history.clear"
  | "settings.get"
  | "settings.update"
  | "profiles.list"
  | "stream.open"
  | "stream.status"
  | "stream.close"
  | "diagnostics.export"
  | "diagnostics.health"
  | "diagnostics.fetch_binaries"
  | "diagnostics.updater_status"
  | "diagnostics.update_component"
  | "capabilities.get";

export class IpcError extends Error {
  readonly code: string;
  readonly retryable: boolean;
  readonly status?: number;
  readonly details: Record<string, unknown>;
  readonly correlationId?: string;

  constructor(error: ProtocolError) {
    super(error.message);
    this.name = "IpcError";
    this.code = error.code;
    this.retryable = error.retryable;
    this.status = error.status;
    this.details = error.details ?? {};
    this.correlationId = error.correlation_id;
  }
}

/** Header that carries the bridge session token. */
const TOKEN_HEADER = "X-VyDrill-Token";
/** Query parameter used when the session token has to travel in the URL. */
const TOKEN_PARAM = "token";
/** Where an explicit session token is kept for the lifetime of the tab. */
const TOKEN_STORAGE_KEY = "vydrill.bridge.token";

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
  private token: string | null | undefined;
  private eventSource: EventSource | null = null;

  /** The session token used by the bridge transport. */
  private getToken(): string | null {
    if (this.token === undefined) {
      this.token = readToken();
    }
    return this.token;
  }

  /**
   * The session token, for the requests that cannot carry a header.
   *
   * A media element asks the bridge for the stream bytes with a plain GET, so
   * the token has to travel in the URL.
   */
  tokenForMedia(): string | null {
    return this.getToken();
  }

  /** Invoke an allowlisted command and return its typed payload. */
  async invoke<T>(
    command: Command,
    payload: Record<string, unknown> = {},
    signal?: AbortSignal,
  ): Promise<T> {
    return this.bridgeInvoke<T>(command, payload, signal);
  }

  private async bridgeInvoke<T>(
    command: Command,
    payload: Record<string, unknown>,
    signal?: AbortSignal,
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
        signal,
      });
    } catch {
      if (signal?.aborted) {
        throw new IpcError({
          code: "BRIDGE_REQUEST_CANCELLED",
          message: "The VyDrill request was cancelled.",
          retryable: true,
        });
      }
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
    this.connectEventStream();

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

/**
 * Build the URL of a media stream served by the local bridge.
 *
 * A `<video>` element cannot attach a header to its request. Same-origin
 * browser sessions are authorized by the private cookie installed at the
 * application root; when the native window opened with an explicit token,
 * that token travels in the query string as a fallback.
 */
export function streamUrl(path: string): string {
  const token = ipc.tokenForMedia();
  if (!token) return path;
  const separator = path.includes("?") ? "&" : "?";
  return `${path}${separator}${TOKEN_PARAM}=${encodeURIComponent(token)}`;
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

  /**
   * Look at an item.
   *
   * `forPlayback` asks for the stream addresses that another program may
   * open — the player reads the media with FFmpeg, not with the extractor
   * that discovered it. The extraction is remembered, so opening the stream
   * straight afterwards does not have to fetch everything a second time.
   */
  discover: (url: string, options?: { forPlayback?: boolean }) =>
    ipc.invoke<{ kind: "media" | "playlist"; media?: MediaInfo; playlist?: PlaylistInfo }>(
      "source.discover",
      { url, for_playback: options?.forPlayback ?? false },
    ),

  /**
   * Search the integrated source for candidate media.
   *
   * The result is discovery metadata only. The selected item is discovered
   * again through `source.discover` before it is played or saved.
   */
  searchSources: (query: string, limit = 10) =>
    ipc.invoke<{ results: SourceSearchResult[] }>("source.search", { query, limit }),

  discoverPlaylist: (url: string) =>
    ipc.invoke<{ playlist: PlaylistInfo }>("playlist.discover", { url }),

  /**
   * The videos the source offers as a follow-up to this one.
   *
   * A single video has no playlist of its own, so this is what the player
   * moves on to when it ends.
   */
  discoverRelated: (url: string) =>
    ipc.invoke<{ playlist: PlaylistInfo }>("playlist.related", { url }),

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

  /**
   * Delete a job from VyDrill, keeping the media the user downloaded.
   *
   * The downloaded video belongs to the user, so it stays on the disk. Only
   * the records go away — along with the partial data of a transfer that
   * never finished, which belongs to no finished file.
   *
   * `deleteMedia` is the explicit opt-in for removing the media too.
   */
  deleteJob: (jobId: string, deleteMedia = false) =>
    ipc.invoke<DeleteResult>("job.delete", { job_id: jobId, delete_media: deleteMedia }),

  probe: (path: string) => ipc.invoke<{ probe: MediaProbeResult }>("media.probe", { path }),

  convert: (path: string, config: JobConfig) =>
    ipc.invoke<{ job_id: string; job: Job }>("media.convert", { path, config }),

  selectDirectory: (title = "Choose a folder") =>
    ipc.invoke<{ path: string | null; cancelled: boolean }>("dialog.select_directory", { title }),

  selectFile: (title = "Choose a file", kind = "media") =>
    ipc.invoke<{ path: string | null; cancelled: boolean }>("dialog.select_file", { title, kind }),

  reveal: (path: string) => ipc.invoke<{ ok: boolean }>("platform.reveal", { path }),

  share: (path: string) => ipc.invoke<{ ok: boolean }>("platform.share", { path }),

  /**
   * Enter or leave Android's native fullscreen mode.
   *
   * Android's WebView does not implement the browser Fullscreen API in a
   * dependable way.  The native shell hides the system bars instead and
   * reports the real state back to the player.
   */
  setNativeFullscreen: (active: boolean) =>
    ipc.invoke<{ ok: boolean; supported: boolean; active: boolean }>(
      "platform.native_fullscreen",
      { active },
    ),

  /**
   * Read Android's native Picture-in-Picture state.
   *
   * Android's Activity owns the floating window, so the web view asks the
   * native shell whether that mode is available and whether it is active.
   */
  nativePictureInPictureStatus: () =>
    ipc.invoke<{ ok: boolean; supported: boolean; active: boolean }>(
      "platform.native_picture_in_picture_status",
    ),

  /**
   * Enter or leave Android's native Picture-in-Picture mode.
   *
   * This is the fallback for web views that implement neither the standard
   * Picture-in-Picture API nor WebKit's older presentation-mode API.
   */
  setNativePictureInPicture: (active: boolean) =>
    ipc.invoke<{ ok: boolean; supported: boolean; active: boolean }>(
      "platform.native_picture_in_picture",
      { active },
    ),

  /**
   * Tell the native shell what the media element is actually doing.
   *
   * The state lets Android's notification and lock-screen controls reflect
   * the real playback state instead of guessing it from the web view.
   */
  setNativeMediaState: (
    state: "playing" | "paused" | "stopped",
    title?: string | null,
    sessionId?: string | null,
    position?: number | null,
  ) =>
    ipc.invoke<{ ok: boolean }>("platform.media_state", {
      state,
      title: title ?? null,
      session_id: sessionId ?? null,
      position_seconds: typeof position === "number" && Number.isFinite(position) ? position : null,
    }),

  /**
   * Read the text on the system clipboard.
   *
   * The web view has no context menu of its own, so the interface asks the
   * engine for the clipboard. Reading is all this does — the user's own
   * clipboard is never written to.
   */
  readClipboardText: () =>
    ipc.invoke<{ ok: boolean; text: string }>("clipboard.read_text", {}),

  /**
   * Put text on the system clipboard.
   *
   * The engine reaches the operating system's native clipboard. This is the
   * only reliable path in Android WebView, including the old releases that
   * VyDrill supports and where the browser clipboard API does not exist.
   */
  writeClipboardText: (text: string) =>
    ipc.invoke<{ ok: boolean }>("clipboard.write_text", { text }),

  searchLibrary: (query = "") => ipc.invoke<{ items: LibraryItem[] }>("library.search", { query }),

  removeFromLibrary: (libraryId: string) =>
    ipc.invoke<{ ok: boolean }>("library.remove", { library_id: libraryId }),

  /**
   * Remove a library entry, keeping the media file on the disk.
   *
   * The file belongs to the user; deleting the entry only removes it from
   * VyDrill.
   */
  deleteLibraryEntry: (libraryId: string) =>
    ipc.invoke<{ ok: boolean; deleted: boolean; path: string; error: string | null }>(
      "library.delete",
      { library_id: libraryId },
    ),

  clearHistory: () => ipc.invoke<{ ok: boolean; removed: number }>("history.clear"),

  getSettings: () => ipc.invoke<{ settings: Settings }>("settings.get"),

  updateSettings: (settings: Partial<Settings>) =>
    ipc.invoke<{ settings: Settings }>("settings.update", { settings }),

  listProfiles: () => ipc.invoke<{ profiles: Profile[] }>("profiles.list"),

  /**
   * Open a streaming playback session for a source.
   *
   * The audio may be levelled to the streaming target and carried at a
   * higher rate than the source offers. Both take a re-encode of the
   * sound on the way past.
   */
  openStream: (
    url: string,
    options?: {
      formatId?: string;
      maxHeight?: number;
      startSeconds?: number;
      audioEnhance?: string | null;
      audioBitrate?: string | null;
      audioOnly?: boolean;
      legacyPlayback?: boolean;
    },
  ) =>
    ipc.invoke<{ session: StreamSession }>("stream.open", {
      url,
      format_id: options?.formatId ?? null,
      max_height: options?.maxHeight ?? null,
      start_seconds: options?.startSeconds ?? null,
      audio_enhance: options?.audioEnhance ?? null,
      audio_bitrate: options?.audioBitrate ?? null,
      audio_only: options?.audioOnly ?? false,
      legacy_playback: options?.legacyPlayback ?? false,
    }),

  /** Read the current state of a streaming playback session. */
  streamStatus: (sessionId: string, signal?: AbortSignal) =>
    ipc.invoke<{ session: StreamSession }>(
      "stream.status",
      { session_id: sessionId },
      signal,
    ),

  /** Close a streaming playback session and release its resources. */
  closeStream: (sessionId: string) =>
    ipc.invoke<{ ok: boolean; session_id: string }>("stream.close", { session_id: sessionId }),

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

  /**
   * The state of the tools that can be updated.
   *
   * The extractor and FFmpeg both move quickly, and a site that changes
   * how it hands out its streams usually needs a newer extractor than the
   * one that is installed.
   */
  updaterStatus: () => ipc.invoke<UpdaterStatus>("diagnostics.updater_status"),

  /**
   * Update one of the tools VyDrill depends on.
   *
   * The update is explicit, and it only ever touches the environment
   * VyDrill itself runs in — a separate downloader of the user's own is
   * left exactly as it was.
   */
  updateComponent: (component: string, checkOnly = false) =>
    ipc.invoke<UpdateResult>("diagnostics.update_component", {
      component,
      check_only: checkOnly,
    }),

  health: () =>
    ipc.invoke<{
      binaries: AppStatus["binaries"];
      capabilities: AppStatus["capabilities"];
      database_healthy: boolean;
      schema_version: number;
    }>("diagnostics.health"),
};

/**
 * Shared types for the VyDrill IPC contract.
 *
 * These mirror the payloads defined by the engine's `ipc/protocol.py` and
 * validated in `ipc/server.py`. The bridge relays these messages between the
 * frontend and the Python engine unchanged.
 */

export const PROTOCOL_VERSION = 1;

/** Every job state the engine can report. */
export type JobState =
  | "DISCOVERING"
  | "READY"
  | "QUEUED"
  | "DOWNLOADING"
  | "PAUSED"
  | "PROCESSING"
  | "VERIFYING"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED";

export type JobPriority = "LOW" | "NORMAL" | "HIGH" | "URGENT";

export type MediaKind = "VIDEO" | "AUDIO" | "VIDEO_ONLY" | "AUDIO_ONLY" | "IMAGE";

export type ProcessingMode = "DIRECT" | "MERGE" | "REMUX" | "TRANSCODE" | "AUDIO_EXTRACT";

export type ThemeMode = "light" | "dark" | "system";

export interface ProtocolError {
  code: string;
  message: string;
  retryable: boolean;
  status?: number;
  details?: Record<string, unknown>;
  correlation_id?: string;
}

export interface MediaFormat {
  format_id: string;
  kind: MediaKind;
  container: string | null;
  ext: string | null;
  url: string;
  width: number | null;
  height: number | null;
  fps: number | null;
  vcodec: string | null;
  acodec: string | null;
  abr: number | null;
  vbr: number | null;
  tbr: number | null;
  asr: number | null;
  language: string | null;
  filesize: number | null;
  filesize_approx: number | null;
  protocol: string | null;
  format_note: string | null;
  has_drm: boolean;
  quality_label: string;
  resolution: string | null;
  extra: Record<string, unknown>;
}

export interface MediaInfo {
  source_key: string;
  url: string;
  title: string;
  adapter_key: string;
  creator: string | null;
  description: string | null;
  duration: number | null;
  thumbnail: string | null;
  upload_date: string | null;
  is_playlist: boolean;
  playlist_count: number | null;
  webpage_url: string | null;
  extractor: string | null;
  formats: MediaFormat[];
  subtitles: Record<string, Array<Record<string, string>>>;
}

/** One candidate returned by the integrated source search. */
export interface SourceSearchResult {
  source_key: string;
  title: string;
  url: string;
  adapter_key: string;
  creator: string | null;
  description: string | null;
  duration: number | null;
  thumbnail: string | null;
  upload_date: string | null;
  view_count: number | null;
  available: boolean;
  live_status: string | null;
}

export interface PlaylistEntry {
  source_key: string;
  ordinal: number;
  title: string;
  url: string;
  duration: number | null;
  thumbnail: string | null;
  creator: string | null;
  available: boolean;
  metadata: Record<string, unknown>;
}

export interface PlaylistInfo {
  source_key: string;
  title: string;
  url: string;
  adapter_key: string;
  creator: string | null;
  thumbnail: string | null;
  description: string | null;
  entries: PlaylistEntry[];
}

export interface JobConfig {
  url: string;
  output_dir: string;
  filename_template: string;
  container: string | null;
  video_format_id: string | null;
  audio_format_id: string | null;
  processing_mode: ProcessingMode;
  audio_format: string | null;
  audio_bitrate: string | null;
  audio_codec: string | null;
  audio_enhance: string | null;
  audio_stream_index: number;
  video_codec: string | null;
  video_height: number | null;
  fps: number | null;
  video_bitrate: string | null;
  crf: number | null;
  preset: string | null;
  custom_format: string | null;
  embed_thumbnail: boolean;
  embed_metadata: boolean;
  embed_subtitles: boolean;
  subtitle_langs: string[];
  write_subs: boolean;
  playlist: boolean;
  playlist_items: string[];
  overwrite: "ask" | "auto-number" | "skip" | "overwrite";
  limit_rate: string | null;
  proxy: string | null;
  cookies_from_browser: string | null;
  extra: Record<string, unknown>;
}

export interface Job {
  id: string;
  state: JobState;
  priority: JobPriority;
  config: JobConfig | null;
  item_id: string | null;
  parent_job_id: string | null;
  source_key: string | null;
  title: string | null;
  attempt_no: number;
  percent: number;
  speed: number | null;
  eta: number | null;
  error_code: string | null;
  error_message: string | null;
  created_at: number;
  updated_at: number;
}

export interface OutputFile {
  id: string;
  job_id: string;
  path: string;
  container: string | null;
  video_codec: string | null;
  audio_codec: string | null;
  size_bytes: number;
  sha256: string | null;
  verified_at: number | null;
  partial: boolean;
}

export interface LibraryItem {
  id: string;
  title: string;
  path: string;
  size_bytes: number;
  container: string | null;
  video_codec: string | null;
  audio_codec: string | null;
  verified_at: number | null;
  missing: boolean;
  tags: string[];
  last_seen_at: number;
}

export interface AudioFormatSpec {
  encoders: string[];
  encoder?: string;
  muxer: string;
  label: string;
  bitrates: string[];
  default_bitrate: string | null;
  max_bitrate: string | null;
  lossless: boolean;
  note: string;
}

export interface AdapterCapabilities {
  key: string;
  display_name: string;
  hosts: string[];
  policy_url: string | null;
  supports_playlists: boolean;
  supports_pause: boolean;
  supports_resume: boolean;
  supports_subtitles: boolean;
  supports_thumbnails: boolean;
  supports_metadata_edit: boolean;
  max_concurrent: number;
  priority?: number;
}

/** A video container the installed FFmpeg can actually write. */
export interface VideoContainerSpec {
  key: string;
  label: string;
  muxer: string;
  muxers: string[];
  video_codecs: string[];
  audio_codecs: string[];
  note: string;
}

/** A video codec the installed FFmpeg can actually encode. */
export interface VideoCodecSpec {
  key: string;
  label: string;
  encoders: string[];
  encoder?: string;
  license: string;
  note: string;
}

/** An audio codec the installed FFmpeg can actually encode. */
export interface AudioCodecSpec {
  key: string;
  label: string;
  encoders: string[];
  encoder?: string;
  license: string;
}

export interface Profile {
  key: string;
  name: string;
  description: string;
  builtin: boolean;
  max_height: number | null;
  audio_only: boolean;
  container: string | null;
  audio_format: string | null;
  audio_bitrate: string | null;
  prefer_stream_copy: boolean;
  max_video_bitrate: number | null;
  embed_thumbnail: boolean;
  extra: Record<string, unknown>;
}

export interface BinaryStatus {
  name: string;
  found: boolean;
  path: string | null;
  version: string | null;
  source: "bundled" | "path" | "user" | "missing";
  error: string | null;
}

export interface JsRuntimeStatus {
  available: boolean;
  name: string | null;
  path: string | null;
  version: string | null;
  error: string | null;
  /**
   * Whether yt-dlp's JavaScript challenge solver is installed.
   *
   * The solver and the runtime are two halves of the same thing: the runtime
   * executes the solver. A machine with only one of them fails on YouTube
   * with "Only images are available for download".
   */
  solver_available: boolean;
  solver_package: string;
  solver_version: string | null;
  solver_error: string | null;
}

export interface AppStatus {
  app_name: string;
  tagline: string;
  version: string;
  protocol_version: number;
  platform: {
    os: string;
    arch: string;
    python: string;
    system: string;
    release: string;
    frozen: boolean;
  };
  paths: {
    data_root: string;
    config_root: string;
    database: string;
    downloads: string;
    logs: string;
    temp: string;
    portable: boolean;
  };
  binaries: {
    healthy: boolean;
    target: string;
    binaries: BinaryStatus[];
  };
  javascript: JsRuntimeStatus;
  capabilities: {
    available: boolean;
    version: string | null;
    configuration: string | null;
    error: string | null;
    encoders: string[];
    muxers: string[];
    filters: string[];
    counts: Record<string, number>;
  };
  queue: {
    counts: Record<JobState, number>;
    pending: number;
  };
  database: {
    schema_version: number;
    path: string;
    healthy: boolean;
  };
  sources: Array<{ adapter_key: string; display_name: string; policy_url: string | null }>;
  uptime_seconds: number;
}

export interface Settings {
  theme: ThemeMode;
  output_dir: string;
  /**
   * The operating system's own Downloads folder.
   *
   * It is offered as the default, so nobody has to name a destination
   * before every single download.
   */
  default_output_dir?: string;
  download_concurrency: number;
  transcode_concurrency: number;
  filename_template: string;
  collision_policy: "ask" | "auto-number" | "skip" | "overwrite";
  notifications: boolean;
  confirm_before_delete: boolean;
  bandwidth_limit: string | null;
  user_ffmpeg_path: string | null;
  user_ffprobe_path: string | null;
  user_javascript_path: string | null;
  proxy: string | null;
  cookies_from_browser: string | null;
  embed_metadata: boolean;
  embed_thumbnail: boolean;
  write_subtitles: boolean;
  subtitle_languages: string[];
  telemetry: boolean;
  /**
   * Whether the user has accepted the VyDrill Educational Use Licence.
   *
   * The acceptance is recorded with the settings, so the application can
   * show when the terms were accepted and which version they were.
   */
  legal_terms_accepted?: boolean;
  /** The version of the licence that was accepted. */
  legal_terms_version?: string;
}

export interface ValidationResult {
  valid: boolean;
  reason: string | null;
  adapter_key: string | null;
  adapter_name: string | null;
  policy_url?: string | null;
}

export interface MediaProbeResult {
  path: string;
  duration: number | null;
  size_bytes: number | null;
  bit_rate: number | null;
  format_name: string | null;
  width: number | null;
  height: number | null;
  video_streams: Array<Record<string, unknown>>;
  audio_streams: Array<Record<string, unknown>>;
  subtitle_streams: Array<Record<string, unknown>>;
  tags: Record<string, string>;
}

export interface JobEvent {
  type: string;
  payload: {
    job_id: string;
    percent?: number;
    speed?: number | null;
    eta?: number | null;
    phase?: string;
    state?: JobState;
    error_code?: string | null;
    error_message?: string | null;
    path?: string;
    size_bytes?: number;
    completed?: number;
    failed?: number;
    total?: number;
  };
}

/** How a stream is delivered to the player. */
export type StreamMode = "proxy" | "live" | "prepare";

/** The lifecycle of one streaming playback session. */
export type StreamStatus = "preparing" | "ready" | "error";

/** One streaming playback session. */
export interface StreamSession {
  session_id: string;
  url: string;
  title: string;
  creator: string | null;
  thumbnail: string | null;
  duration: number | null;
  /**
   * `proxy` streams straight from the source, `live` writes a fragmented
   * MP4 as the data arrives, `prepare` waits for the whole merge.
   */
  mode: StreamMode;
  status: StreamStatus;
  error: string | null;
  percent: number;
  format_id: string | null;
  quality_label: string | null;
  ext: string;
  content_type: string;
  size_bytes: number | null;
  /**
   * Where this session's media begins, in seconds from the start of the
   * source. A session opened at a position — because the quality changed
   * half-way through — starts there, and the player adds the offset to
   * every timestamp it shows.
   */
  start_seconds: number;
  /**
   * The loudness enhancement that was applied to the audio, if any. The
   * sound was re-encoded on the way past to carry it.
   */
  audio_enhance: string | null;
  /** The rate the audio is carried at, in kbps, when it is re-encoded. */
  audio_bitrate: string | null;
  /**
   * Whether this session carries only the source's audio track. No video is
   * fetched or decoded, which reduces the data used while the music plays.
   */
  audio_only: boolean;
  /** The bridge path that serves the media bytes. */
  stream_path: string;
  created_at: number;
}

/** The result of deleting a job and the files it left behind. */
export interface DeleteResult {
  ok: boolean;
  job_id?: string;
  deleted_files?: string[];
  failed_files?: string[];
  files_kept?: string[];
}

/** One tool that VyDrill depends on and that can be updated. */
export interface UpdatableComponent {
  /** The identifier the update is asked for: `yt-dlp` or `ffmpeg`. */
  key: string;
  /** The name shown on the screen. */
  label: string;
  /** The version that is installed, when it is known. */
  installed: string | null;
  /** The newest published version, when it could be read. */
  latest: string | null;
  /**
   * Whether a newer version is published. `null` means the check could not
   * be made — the machine may be offline.
   */
  update_available: boolean | null;
  /** Where the tool was found. */
  location: string | null;
  /** A note about the tool, shown under its version. */
  detail: string | null;
  /** Whether the tool can be updated from here. */
  can_update: boolean;
}

/** The state of every tool that can be updated. */
export interface UpdaterStatus {
  components: UpdatableComponent[];
  /** The interpreter VyDrill runs in. */
  python: string;
  /** The environment the interpreter belongs to. */
  environment: string;
  /** Whether packages can be installed at all. */
  can_update: boolean;
}

/** What an update of one component did. */
export interface UpdateResult {
  ok: boolean;
  component: string;
  updated: boolean;
  checked_only?: boolean;
  before?: string | null;
  after?: string | null;
  message?: string;
  output?: string;
  status?: UpdatableComponent;
}

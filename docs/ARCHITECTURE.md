# VyDrill Architecture

This document describes the internal architecture of the VyDrill media engine and
desktop shell. Section numbers are stable and intended to be cited from source
code and documentation — see the cross-references below.

---

## 4. Job State Machine

### §4.1 State Definitions and Legal Transitions

Every job in VyDrill follows a single authoritative state machine defined in
`backend/vydrill_engine/domain/jobs.py`. The states are:

| State | Meaning | Terminal? |
|-------|---------|-----------|
| `DISCOVERING` | Source metadata is being fetched | No |
| `READY` | Discovery complete; the job is ready to be queued | No |
| `QUEUED` | Waiting for a worker slot | No |
| `DOWNLOADING` | Media segments are being transferred | No |
| `PAUSED` | Explicit user pause; may be resumed or cancelled | No |
| `PROCESSING` | FFmpeg post-processing (merge, remux, transcode) | No |
| `VERIFYING` | Output existence, non-emptiness, probe readability | No |
| `COMPLETED` | All checks passed; library record written | **Yes** |
| `FAILED` | An error occurred; details in the job log | **Yes** |
| `CANCELLED` | User requested cancellation; partial output removed | **Yes** |

Legal transitions are encoded as a static `TRANSITIONS` map. Every non-terminal
state may transition to `FAILED` or `CANCELLED` at any time. The job service
validates every state change and raises `InvalidTransitionError` on an illegal
move.

The machine is unit-tested (`backend/tests/test_job_state_machine.py`) and
integration-tested via the job service (`backend/tests/test_job_service.py`).

---

## 5. Performance Policy

### §5.2 Concurrency Limits

The engine separates *download* concurrency from *transcode* concurrency:

| Resource | Default Limit | Rationale |
|----------|---------------|-----------|
| Download workers | 2 | Network saturation without excessive memory |
| Transcode workers | 1 | CPU-bound; one FFmpeg per core keeps latency predictable |

Both limits are configurable in Settings. They are enforced by two independent
`ThreadPoolExecutor` instances inside the job service.

---

## 6. Output Format Catalogue and Capability Gating

### §6 Catalogue Overview

`backend/vydrill_engine/media/formats.py` defines the **canonical output
format catalogue** — the formats the UI may offer. Each entry lists:

* `muxer` — the FFmpeg output format name
* `encoders` — ordered list of FFmpeg encoder names; the first supported
  encoder wins
* `bitrates` — the ladder of bitrates the format can carry (trimmed at
  runtime by the capability probe)
* `extensions` — output file extension(s)

The catalogue is deliberately data-driven: **nothing in this file promises a
specific output will work**. The UI only ever offers formats whose muxer and
encoder are present in the *installed* FFmpeg build.

### §6.2 Container Candidates

`MediaFormat` (in `domain/models.py`) represents a single container candidate
offered by the UI. It carries the muxer name, encoder name, bitrate, extension
and the resolved capabilities. The UI builds its format dropdown from the
intersection of what the *source* provides and what the *local FFmpeg* can
produce.

### §6.3 Muxing Constraints

Every entry in `AUDIO_OUTPUT_FORMATS` and `VIDEO_OUTPUT_FORMATS` respects the
fundamental rule: **never offer a combination that cannot be muxed**. The
catalogue explicitly pairs each encoder with its compatible muxer. The UI
filters at runtime, but the catalogue is the first line of defence.

### §6.4 FFmpeg Capability Gating

At startup (and on demand via Diagnostics → Refresh Capabilities) the engine
probes the local FFmpeg build via `backend/vydrill_engine/media/capabilities.py`.
The probe runs a minimal encode test for each encoder in the catalogue and
records:

* supported muxers
* supported encoders
* per-encoder bitrate ceiling

The `CapabilitySnapshot` is then used by the format service to trim the
catalogue. A format whose encoder is missing, whose muxer is missing, or whose
requested bitrate exceeds the tested ceiling is **never shown in the UI**.

### §6.5 Smart Output Profiles

`backend/vydrill_engine/application/profiles.py` defines named output policies
(`Profile`). A profile specifies:

* preferred video format (or `best`)
* preferred audio format (or `best`)
* container preference
* post-processing options (e.g. embed thumbnail, embed chapters)

Profiles are **applied at enqueue time** — the resolved format selection is
copied into each job. Later edits to a profile never change historical jobs.

---

## 7. User Interface

### §7.1 Design Tokens

All colours, spacing, radii and motion values are defined as CSS custom
properties in `apps/desktop/frontend/src/index.css`. The light palette is the
default; adding `.dark` to the `<html>` element switches to the dark palette.
Every token is semantic (e.g. `--color-surface`, `--color-primary`,
`--color-status-error`) so components never hard-code a hex value. Colour is
never the sole status indicator — each state also carries a label and an icon.

### §7.2 Navigation Model

The application shell (`apps/desktop/frontend/src/app/App.tsx`) owns a single
navigation rail with the following destinations:

| Label | Route key | Screen component |
|-------|-----------|------------------|
| Dashboard | `dashboard` | `Dashboard.tsx` |
| Downloader | `downloader` | `Downloader.tsx` |
| Stream | `stream` | `Stream.tsx` |
| Playlist | `playlist` | `Playlist.tsx` |
| Queue | `queue` | `Queue.tsx` |
| Converter | `converter` | `Converter.tsx` |
| Media Library | `library` | `Library.tsx` |
| History | `history` | `History.tsx` |
| Settings | `settings` | `Settings.tsx` |
| Diagnostics | `diagnostics` | `Diagnostics.tsx` |
| Terms & Legal | `terms` | `Terms.tsx` |

Navigation is in-memory only — there is no URL routing. The active screen is
held in React state.

### §7.3 Screens

Each screen is a self-contained React component under
`apps/desktop/frontend/src/features/<name>/`:

| Screen | Key responsibilities |
|--------|----------------------|
| Dashboard | Aggregate status, quick actions, recent jobs |
| Downloader | URL input, source validation, format/profile picker, enqueue |
| Stream | Live playback of a source without download |
| Playlist | Playlist discovery, per-item selection, bulk enqueue |
| Queue | Job list with pause/resume/cancel/retry, progress |
| Converter | Local file input, format picker, transcode/extract |
| Media Library | Searchable index of completed jobs, reveal/remove |
| History | Full job log with filters and export |
| Settings | Engine options, binary paths, profiles, theme |
| Diagnostics | Health check, binary capabilities, updater, export bundle |
| Terms & Legal | Licence, third-party notices, acceptable use |

### §7.4 Streaming Playback

`backend/vydrill_engine/streaming/stream_service.py` implements three
strategies, chosen per source:

| Strategy | When used | How it works |
|----------|-----------|--------------|
| `proxy` | Single file with both video + audio | Streamed through the bridge without touching disk; seeking works |
| `live` | Separate video + audio streams (typical YouTube >360p) | FFmpeg reads both and writes a **fragmented MP4** into the cache; bridge serves the growing file |
| `file` | Pre-downloaded file in the library | Direct byte-range serving from disk |

The bridge endpoint is `GET /api/v1/stream/<id>` with byte-range support.
Playback never writes the complete file to disk — the cache fragment is
transient and cleaned up on stream close.

---

## 9. Platform Abstraction and Application Services

### §9.1 Platform Adapter

`backend/vydrill_engine/platform/__init__.py` exports a thin adapter surface
with exactly five operations:

| Operation | Module |
|-----------|--------|
| Native file dialogs / reveal in file manager | `dialogs.py` |
| Application data / config locations | `paths.py` |
| FFmpeg / FFprobe binary resolution | `binaries.py` |
| JavaScript runtime discovery | `js_runtime.py` |
| External tool updater | `updater.py` |

Every desktop build and the Android build share this surface. The platform
layer contains **no business logic** — it only bridges OS differences.

### §9.2 Engine Command Dispatch

`backend/vydrill_engine/ipc/server.py` owns the **command allowlist** and the
request/response contract. It is transport-agnostic: `IpcServer.handle_message`
takes a request dictionary and returns a response dictionary. The same
commands are driven over:

* The newline-delimited JSON sidecar protocol (IPC protocol §9.3)
* The desktop bridge's local HTTP transport (`bridge.py`)

The allowlist is explicit — there is no generic "execute" or "read file"
command. Commands are grouped by domain:

| Domain | Commands |
|--------|----------|
| `app` | `get_status` |
| `source` | `validate_url`, `list`, `search`, `discover` |
| `playlist` | `discover`, `related`, `enqueue` |
| `job` | `create`, `list`, `get`, `pause`, `resume`, `cancel`, `retry`, `delete` |
| `media` | `probe`, `convert` |
| `dialog` | `select_directory`, `select_file` |
| `platform` | `reveal`, `share`, `native_fullscreen`, `native_picture_in_picture`, `native_picture_in_picture_status`, `media_state` |
| `clipboard` | `read_text`, `write_text` |
| `library` | `search`, `remove`, `delete` |
| `history` | `clear` |
| `settings` | `get`, `update` |
| `profiles` | `list` |
| `stream` | `open`, `status`, `close` |
| `diagnostics` | `export`, `health`, `fetch_binaries`, `updater_status`, `update_component` |

### §9.3 Sidecar IPC Protocol

The sidecar (the frozen PyInstaller bundle) communicates with the engine
process over **newline-delimited JSON on stdin/stdout**:

* **stdout** — reserved exclusively for protocol messages
* **stderr** — carries logs (never parsed by the protocol layer)

Every message carries `protocol_version`, `request_id`, `type` (`request` or
`response`) and `payload`. The engine sends unsolicited `Event` frames
(§12.3) interleaved with responses. Messages are validated, size-bounded
(max 1 MiB), and correlated by request id. The protocol is defined in
`backend/vydrill_engine/ipc/protocol.py`.

### §9.4 Application Services

The engine is composed by `backend/vydrill_engine/application/bootstrap.py`,
which wires the following services:

| Service | Module | Responsibilities |
|---------|--------|------------------|
| **Bootstrap** | `bootstrap.py` | Container wiring, migration runner, binary health check, active-job reconciliation |
| **Discovery** | `discovery.py` | URL validation, adapter selection, metadata normalisation, playlist routing |
| **Source Registry** | `source_adapters/registry.py` | Deterministic adapter priority (site-specific beats universal) |
| **Job Service** | `job_service.py` | State machine, source adapter driver, FFmpeg post-processing, output verification, library record |

The job service is the **only** place that mutates job state. It coordinates
the worker pool (§12.1), the FFmpeg process executor (§11.2), the output
verifier (§11.5), and the persistence layer (§13).

---

## 10. External Tool Resolution and Release Artefacts

### §10.1 Building Binaries for a Target Platform

`build/scripts/build-ffmpeg.sh` builds FFmpeg from source **on the target
operating system**. FFmpeg is not cross-compiled by this project. The script
accepts targets:

* `linux-x86_64`
* `linux-arm64`
* `windows-x86_64` (MSYS2 / Git Bash)
* `macos-x86_64`
* `macos-arm64`

The default build is LGPL; `--gpl` enables libx264/libx265 and changes the
licence to GPL-3.0-or-later.

### §10.2 Application Data Locations

`backend/vydrill_engine/platform/paths.py` defines OS-appropriate data roots:

| Platform | Default Data Root | Override |
|----------|-------------------|----------|
| Linux | `~/.local/share/VyDrill` | `VYDRILL_DATA_ROOT` |
| macOS | `~/Library/Application Support/VyDrill` | `VYDRILL_DATA_ROOT` |
| Windows | `%LOCALAPPDATA%\VyDrill` | `VYDRILL_DATA_ROOT` |
| Android | App-specific internal storage | (not configurable) |

A portable mode stores data beside the application when explicitly requested
and the folder is writable.

### §10.3 Release Artefacts and Provenance

Every release publishes **verified artefacts as GitHub Release assets**,
never as git blobs:

| Artefact | Size class | Signature |
|----------|------------|-----------|
| Linux `.deb` / `.tar.xz` | ~100–200 MB | GPG detached (`.asc`) + `dpkg-sig` |
| Windows `.msi` / `.tar.xz` | ~400–650 MB | Authenticode (timestamped) + GPG detached (`.asc`) |
| Android `.apk` (universal / arm64 / armv7) | ~20–85 MB | `apksigner` v1+v2 |

The release manifest `SHA256SUMS` covers all assets and is itself signed
(`SHA256SUMS.asc`). The GPG public key is `certs/vydrill-release-signing-key.asc`.

### §10.4 External Tool Resolution (Binaries, JS Runtime, Updater)

The engine resolves external tools at runtime; the desktop installers do not
ship per-OS binaries. The resolution order is:

1. User-configured external path (validated, advanced setting)
2. Android: exact FFmpeg/FFprobe executables packaged in the APK
3. `static-ffmpeg` Python package (pip-installable, selects the right build
   for the running OS/CPU)
4. Repository-staged binaries in `tools/ffmpeg/binaries/` (development)
5. `ffmpeg` / `ffprobe` on `PATH`

The JavaScript runtime for `yt-dlp` (YouTube challenge solver) is resolved
by `js_runtime.py` in this order:

1. User-configured path (Settings)
2. Bundled QuickJS-NG (the installers are self-contained and include it)
3. First supported runtime on `PATH` (`deno`, `node`, `quickjs`, `bun`)

The updater (`updater.py`) is an **explicit user action** from the
Diagnostics screen. It installs yt-dlp into the *very interpreter running
VyDrill* (`sys.executable`) and updates FFmpeg via `static-ffmpeg`. Nothing
is replaced silently.

---

## 11. Media Pipeline

### §11.1 FFprobe Inspection Service

`backend/vydrill_engine/media/probe.py` extracts structured metadata from a
media file using FFprobe. All subprocess calls use argument arrays — never
shell strings — so metadata from an untrusted source can never inject shell
syntax. The result is a `MediaProbe` dataclass (duration, streams, format,
bitrate, chapters, tags).

### §11.2 FFmpeg Process Execution

`backend/vydrill_engine/media/process.py` is the **only** place that spawns
FFmpeg. Safety rules:

* Arguments are always a **list** — never a shell string
* No user-supplied value is interpolated into a shell command
* stderr is captured with a bounded size and redacted before surfacing
* Processes can be cancelled by terminating the child and its process group

The executor handles: stream copy (merge), remux, transcode, audio extraction,
and fragmented MP4 segment writing for live streaming.

### §11.3 Codec and Licensing Constraints

The default FFmpeg build is LGPL and contains no GPL or nonfree components.
This has two practical consequences:

1. `configure` refuses to build a GPL library unless `--enable-gpl` is passed
2. Linking `libx264` or `libx265` makes the binary GPL, changing the
   redistribution obligations for the whole application

Therefore H.264/H.265 *encoding* is **not** offered by default. It is only
available when the user points VyDrill at their own FFmpeg build via the
`user_ffmpeg_path` setting, or when a `--gpl` build is made explicitly.

### §11.4 Third-Party Notices for Bundled Binaries

`tools/ffmpeg/licenses/THIRD_PARTY_NOTICES.md` ships **with the bundled FFmpeg
and FFprobe binaries**. The project-wide notice (Python, Node, Rust, fonts) is
at `docs/THIRD_PARTY_NOTICES.md`. The release checklist requires that the
binary notice matches the actual binaries shipped.

### §11.5 Output Verification

`backend/vydrill_engine/media/verify.py` runs after every FFmpeg job. A job
is only marked `COMPLETED` when:

1. The output file exists
2. The file is non-empty
3. FFprobe reads it without error
4. The probe result contains the expected streams (video/audio per job type)
5. The duration matches the source (within a small tolerance)

Truncated or corrupt files are rejected and the job transitions to `FAILED`.

---

## 12. Download and Job Orchestration

### §12.1 Download Worker Pool

`backend/vydrill_engine/download/worker.py` implements a bounded pool of
worker threads. Download concurrency and transcode concurrency are separate
limits (§5.2). Every job has a cancellation event so the UI can stop an
in-flight transfer or FFmpeg process promptly.

### §12.2 Job Orchestration

`backend/vydrill_engine/application/job_service.py` is the central
orchestrator. It:

1. Runs the state machine (§4.1)
2. Drives the source adapter for discovery and segment download
3. Invokes FFmpeg for post-processing (§11.2)
4. Verifies the output (§11.5)
5. Writes the library record (§13)

It is the **only** place that mutates job state.

### §12.3 Engine Events

The `EventDispatcher` (in `bootstrap.py`) is a late-bound fan-out point for
engine events. The desktop shell installs the sink **after** the engine is
composed (the bridge must exist first). Services forward to the dispatcher,
which resolves the installed sink at call time.

Event types emitted by the job service:

| Event | Payload | When |
|-------|---------|------|
| `job.created` | `{title, url}` or `{title, playlist: true}` | Job enqueued |
| `job.progress` | `{percent, phase}` | Downloading / processing / retrieving |
| `job.completed` | `{items}` | All checks passed |
| `job.failed` | `{code, message, retryable, details}` | Terminal failure |
| `job.deleted` | `{removed, failed}` | Batch delete from history |

The bridge surfaces these as a Server-Sent Events stream at
`GET /api/v1/events`.

### §12.4 Playlists

`PlaylistEntry` (in `domain/models.py`) represents one item in a discovered
playlist. The playlist discovery path (`playlist.discover` command) returns a
`PlaylistInfo` with an ordered list of entries. The UI allows per-item
selection and bulk enqueue (`playlist.enqueue`). Child jobs are re-driven by
their parent job; only the parent is queued in the worker pool.

### §12.5 Filename Sanitisation

`backend/vydrill_engine/download/filenames.py` implements:

* **Templating** — `{{title}}`, `{{id}}`, `{{ext}}`, `{{date}}`, `{{ordinal}}`
* **Sanitisation** — strips control characters, reserved Windows device names
  (`CON`, `PRN`, `AUX`, `NUL`, `COM1`…`COM9`, `LPT1`…`LPT9`), path separators
* **Collision resolution** — appends ` (1)`, ` (2)`, … measured in **bytes**,
  with room reserved for the suffixes appended in flight

The sanitiser defends against the path-traversal threat in §16.1. It is
deliberately conservative while keeping meaningful Unicode intact.

---

## 13. Persistence Layer

### §13 SQLite Persistence

`backend/vydrill_engine/persistence/__init__.py` exports a SQLite-backed
persistence layer. The database stores **metadata and job state only** — never
media binaries. Foreign keys are enabled on every connection.

### §13.1 Data Model and Repositories

`backend/vydrill_engine/domain/models.py` defines the canonical in-memory
entities: `Source`, `Playlist`, `MediaItem`, `Job`, `JobConfig`, `OutputFile`,
`Setting`, `Profile`. They are converted to/from plain dictionaries at the IPC
boundary so the wire format stays explicit and stable.

`backend/vydrill_engine/persistence/repositories.py` provides typed
repositories:

* `SourceRepository` — sources and playlists
* `JobRepository` — jobs, attempts, events
* `LibraryRepository` — completed media items
* `OutputRepository` — output file records
* `SettingRepository` — key-value settings

### §13.3 / §13.4 Versioned Migrations and Backups

`backend/vydrill_engine/persistence/migrations.py` defines numbered migrations
as tuples of SQL statements. Each migration runs inside a transaction; the
schema version is tracked in `schema_version`. Before a migration runs, a
timestamped backup of the database is created and verified.

---

## 15. Command Surface and Error Envelope

### §15 Command Surface

The IPC command surface is the explicit allowlist in §9.2. Every command is
namespaced (`domain.action`) and validated before dispatch. Unknown commands
return `COMMAND_NOT_ALLOWED`.

### §15.1 Application Status

`app.get_status` returns the status payload defined in `bootstrap.py.status()`:

```json
{
  "app_name": "VyDrill",
  "version": "1.0.0",
  "protocol_version": 1,
  "platform": { "os": "...", "arch": "...", "python": "...", "frozen": true },
  "paths": { "data_root": "...", "database": "...", "downloads": "...", "logs": "...", "temp": "..." },
  "jobs": { "QUEUED": 0, "DOWNLOADING": 1, ... },
  "binaries": { "ffmpeg": "...", "ffprobe": "...", "js_runtime": "..." }
}
```

### §15.3 Error Envelope

Every error surfaced to the UI carries a stable machine-readable `code` and a
human-readable `message`. Raw stack traces are never sent to the frontend; they
are written to the job log instead. The envelope is defined in
`domain/errors.py`:

```json
{
  "code": "SOURCE_DRM_PROTECTED",
  "message": "This content is protected by DRM and cannot be downloaded.",
  "retryable": false,
  "details": { "source_key": "youtube", "url": "https://..." }
}
```

---

## 16. Security Model

### §16 Bridge Security

The local bridge (`apps/desktop/shell/vydrill_desktop/bridge.py`) is a
**loopback-only** HTTP server binding to `127.0.0.1`. It exposes exactly:

* `GET /` — the compiled user interface
* `POST /api/v1/<command>` — one engine command
* `GET /api/v1/events` — Server-Sent Events stream
* `GET /api/v1/stream/<id>` — media bytes for streaming playback

Security controls:

1. **Host / Origin checks** — blocks DNS rebinding and cross-site requests
2. **No CORS headers** — a browser on another origin cannot read any response
3. **Private session cookie** — a `HttpOnly`, `SameSite=Strict` cookie is
   installed on first root request; commands, events, media and assets require
   this cookie (or the explicit per-session token carried by the native
   window's opening URL)
4. **Token header** — native window uses `X-VyDrill-Token` header instead of
   the cookie
5. **Static file confinement** — assets served only from the UI asset directory

The plain root is deliberately available to a local browser so users do not
need a token in the address bar. It is not an unauthenticated API: the
commands, events, media and assets still require the private cookie or the
explicit token, and the `Host`/`Origin` checks apply throughout.

### §16.1 Path Traversal / File Naming

The filename sanitiser (§12.5) strips path separators (`/`, `\`), Windows
device names, and control characters. The output verifier (§11.5) resolves
the final path and confirms it lives inside the designated downloads folder.
No user-supplied path component is ever passed to a shell command.

### §16.2 URL Policy

`backend/vydrill_engine/application/url_policy.py` guards against SSRF, DNS
rebinding and protocol smuggling:

* Only `https://` is accepted by default (HTTP only for adapters that require it)
* `file://`, `ftp://`, `gopher://` and custom schemes are rejected
* Loopback, private, link-local, multicast, reserved and cloud-metadata
  addresses are blocked
* Redirects are re-validated at every hop

### §16.3 Non-Destructive Deletion

`library.delete` removes the library record **only** — the media file on disk
is never touched. `library.remove` removes the record and moves the file to a
trash folder (configurable). `history.clear` removes job metadata and events.

---

## 17. Error Taxonomy and Diagnostics

### §17.1 Structured Exception Taxonomy

All engine exceptions inherit from `VyDrillError` (`domain/errors.py`). The
hierarchy:

```
VyDrillError (code=INTERNAL_ERROR)
├── InputError (INPUT_INVALID)
│   ├── InvalidUrlError (INPUT_INVALID_URL)
│   ├── InvalidOutputPathError (INPUT_INVALID_OUTPUT_PATH)
│   └── InvalidOptionError (INPUT_INVALID_OPTION)
├── SourceError (SOURCE_UNAVAILABLE)
│   ├── SourceNotSupportedError (SOURCE_NOT_SUPPORTED)
│   ├── SourceGeoBlockedError (SOURCE_GEO_BLOCKED)
│   ├── SourceDrmProtectedError (SOURCE_DRM_PROTECTED)
│   ├── SourceAgeRestrictedError (SOURCE_AGE_RESTRICTED)
│   └── SourcePrivateError (SOURCE_PRIVATE)
├── SecurityError (SECURITY_VIOLATION)
│   ├── SsrfBlockedError (SECURITY_SSRF_BLOCKED)
│   ├── DnsRebindingBlockedError (SECURITY_DNS_REBINDING)
│   └── PathTraversalBlockedError (SECURITY_PATH_TRAVERSAL)
├── MediaError (MEDIA_ERROR)
│   ├── CorruptMediaError (MEDIA_CORRUPT)
│   └── OutputVerificationError (MEDIA_VERIFICATION_FAILED)
├── MigrationError (MIGRATION_FAILED)
└── InvalidTransitionError (INVALID_STATE_TRANSITION)
```

Every code is stable and documented. The UI maps codes to user-facing messages
with retry actions where `retryable=true`.

Source failures are told apart by the wording the source itself used. A
**bot challenge** (`SOURCE_CHALLENGE_FAILED`, retryable) means the media is
public and the source only wants a browser to answer on the client's behalf,
so a JavaScript runtime (§10.4) may retry it. An **access restriction**
(`SOURCE_ACCESS_RESTRICTED` and its siblings, never retryable) means the media
itself is withheld — private, age-gated, member-only, DRM-protected,
copyrighted or geo-blocked — and no runtime may answer it.
`source_adapters/translate.py` owns the mapping; `source_adapters/ytdlp.py`
classifies a failure for the runtime retry with the same vocabulary.

### §17.3 Structured Logging and Diagnostic Bundles

`backend/vydrill_engine/diagnostics/logging.py` configures JSON-lines logging
with:

* Timestamp, level, component, correlation id
* Size- and age-based rotation (2 MiB × 5 files by default)
* Redaction of credentials, cookies and secret query parameters

A **diagnostic bundle** (`diagnostics.export` command) is a zip containing:

* Recent logs (redacted)
* Binary health report (`diagnostics.health`)
* Capability snapshot (§6.4)
* Job state summary
* Configuration snapshot (settings with secrets redacted)
* Database schema version and row counts

---

## 19. Checksums

### §19.1 Release Checksums

`build/scripts/fetch-prebuilt-ffmpeg.sh` verifies downloaded prebuilt FFmpeg
binaries against a checksum manifest. The manifest is generated by the
release pipeline and covers every target's binaries.

---

## 20. Release Assets

### §20.1 Release Attachments

All release artefacts are published as **GitHub Release assets** (2 GiB/file
limit). Nothing is committed to git history. The asset list includes:

* 4 Linux installers (amd64/i386 × .deb/.tar.xz)
* 4 Windows installers (amd64/i386 × .msi/.tar.xz)
* 4 GPG detached signatures (`.tar.xz.asc`)
* 8 Android APKs (full + YouTube × universal/arm64/armv7/alias)
* `SHA256SUMS` and `SHA256SUMS.asc`

The GitHub repo description is "From Stream to Storage".

---

## Cross-Reference Map

| Source location | Architecture section |
|-----------------|----------------------|
| `.gitignore` (release asset rules) | §10.3, §20.1 |
| `apps/desktop/frontend/src/app/App.tsx` | §7.2 |
| `apps/desktop/frontend/src/features/*/*.tsx` | §7.3 |
| `apps/desktop/frontend/src/index.css` | §7.1 |
| `apps/desktop/shell/tests/test_bridge.py` | §16 |
| `apps/desktop/shell/vydrill_desktop/bridge.py` | §16 |
| `backend/tests/test_challenge_diagnosis.py` | §9.4, §12.3 |
| `backend/tests/test_event_dispatch.py` | §12.3 |
| `backend/tests/test_filenames.py` | §12.5, §16.1 |
| `backend/tests/test_ipc_protocol.py` | §15.3 |
| `backend/tests/test_job_service.py` | §4.1 |
| `backend/tests/test_job_state_machine.py` | §4.1 |
| `backend/tests/test_js_runtime.py` | §10.4 |
| `backend/tests/test_js_retry.py` | §10.4, §17.1 |
| `backend/tests/test_long_titles.py` | §12.5 |
| `backend/tests/test_persistence.py` | §13 |
| `backend/tests/test_profiles.py` | §6.5 |
| `backend/tests/test_streaming.py` | §7.4 |
| `backend/tests/test_updater.py` | §10.4 |
| `backend/tests/test_url_policy.py` | §16.2 |
| `backend/tests/test_worker_pool.py` | §12.1 |
| `backend/tests/test_ytdlp_output.py` | §9.3 |
| `backend/vydrill_engine/application/bootstrap.py` | §9.4, §15.1 |
| `backend/vydrill_engine/application/discovery.py` | §9.4 |
| `backend/vydrill_engine/application/job_service.py` | §9.4, §12.2 |
| `backend/vydrill_engine/application/profiles.py` | §6.5 |
| `backend/vydrill_engine/application/url_policy.py` | §16.2 |
| `backend/vydrill_engine/diagnostics/logging.py` | §17.3, §9.3 |
| `backend/vydrill_engine/domain/errors.py` | §17.1, §15.3 |
| `backend/vydrill_engine/domain/jobs.py` | §4.1, §12.2 |
| `backend/vydrill_engine/domain/models.py` | §13.1, §11.2, §6.2, §12.4, §11.1 |
| `backend/vydrill_engine/download/filenames.py` | §12.5, §16.1 |
| `backend/vydrill_engine/download/worker.py` | §12.1, §5.2 |
| `backend/vydrill_engine/ipc/protocol.py` | §9.3 |
| `backend/vydrill_engine/ipc/server.py` | §9.2, §15 |
| `backend/vydrill_engine/media/capabilities.py` | §6.4 |
| `backend/vydrill_engine/media/formats.py` | §6, §6.4, §6.3 |
| `backend/vydrill_engine/media/probe.py` | §11.1 |
| `backend/vydrill_engine/media/process.py` | §11.2 |
| `backend/vydrill_engine/media/verify.py` | §11.5 |
| `backend/vydrill_engine/persistence/__init__.py` | §13 |
| `backend/vydrill_engine/persistence/migrations.py` | §13.3, §13.4 |
| `backend/vydrill_engine/persistence/repositories.py` | §13.1 |
| `backend/vydrill_engine/platform/__init__.py` | §9.1 |
| `backend/vydrill_engine/platform/binaries.py` | §10.4 |
| `backend/vydrill_engine/platform/dialogs.py` | §9.1 |
| `backend/vydrill_engine/platform/js_runtime.py` | §10.4 |
| `backend/vydrill_engine/platform/paths.py` | §10.2 |
| `backend/vydrill_engine/platform/updater.py` | §10.4 |
| `backend/vydrill_engine/source_adapters/base.py` | §12.3 |
| `backend/vydrill_engine/source_adapters/registry.py` | §9.4 |
| `backend/vydrill_engine/streaming/stream_service.py` | §7.4 |
| `build/scripts/build-ffmpeg.sh` | §10.1, §10.3, §11.3 |
| `build/scripts/fetch-prebuilt-ffmpeg.sh` | §10.3, §19.1 |
| `tools/ffmpeg/licenses/THIRD_PARTY_NOTICES.md` | §11.4 |

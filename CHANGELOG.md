# Changelog

All notable changes to VyDrill are recorded here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Security

- **The release signing credentials were rotated.** The Android release
  keystore password and the Authenticode certificate password that were
  hardcoded in earlier repository history are treated as compromised and
  have been revoked. Both credentials were regenerated from scratch, every
  APK and every MSI was re-signed with the new material and re-verified, and
  the new passwords are now supplied through `VYDRILL_RELEASE_PASSWORD` and
  `VYDRILL_CERT_PASS`. The new passwords are stored outside the repository.
  The GPG release key was not rotated: its private half never left the
  release machine.
- **The single-instance lock is private on Windows as well.** The lock file
  carries the token that authorises the local command API. The `0o600` mode
  it is created with says nothing on Windows — there are no permission bits
  there — so the file used to inherit whatever access control list its
  folder carried. The list is now replaced with one that names only the
  current user, the local system account and the administrators. The owner
  keeps full access either way. The diagnostic archive, which holds the paths
  of everything the user has downloaded, is protected the same way.
- **The single-instance guard no longer mistakes a live process for a dead
  one on Windows.** The liveness check used `os.kill(pid, 0)`, which is a
  harmless existence probe on POSIX. On Windows the signal number zero is
  `CTRL_C_EVENT`: the call delivered an interrupt to a console process, and
  failed with `ERROR_INVALID_ACCESS` for a process without one — which the
  guard read as "the other instance is gone". A second copy could therefore
  take the lock and open a second window over the first. The check now opens
  the process for synchronisation and asks Windows directly.

### Added

- **`vydrill_engine.platform.file_privacy`** — the helper that keeps the files
  which carry a secret away from the other users of the machine: a permission
  mode on POSIX, an access control list on Windows. The diagnostic archive is
  protected with it as well as the lock file.

- **`.github/actions/provision-ffmpeg`** — a composite action that installs
  FFmpeg and FFprobe on a runner with the package manager of its operating
  system, and reports the build that was installed.
- **`docs/ARCHITECTURE.md`** — the public architecture document. It carries
  the section numbering that the source files, tests and documentation cite,
  so every `architecture §X` cross-reference in the tree resolves to a
  section that exists. `scripts/check_architecture_refs.py` enforces this in
  CI.
- **`scripts/make_release_manifest.sh`** — writes the signed `SHA256SUMS`
  manifest that covers every release attachment, and refuses to publish a
  partial manifest.
- **`scripts/rotate_signing_credentials.sh`** — regenerates both release
  credentials and re-signs every published artefact.

### Changed

- **Continuous integration provisions FFmpeg on every runner.** The engine
  needs FFmpeg and FFprobe to probe a file, to discover the formats it may
  offer and to convert anything. The media tests therefore skip themselves
  when the tools are missing, which meant that a runner without FFmpeg
  quietly ran less of the suite than it reported. The test matrix now
  installs the tools, and the media suite is no longer a separate job: every
  matrix leg runs the whole suite.
- **The macOS leg moved into a workflow of its own** (`ci-macos.yml`). The
  macOS runner pool is the scarcest resource in the hosted fleet, and a job
  that waits for a runner can be cancelled by the platform before it is ever
  scheduled. The leg now runs as a single job — plus a nightly schedule —
  so that a starved runner can never turn the main matrix red.
- **The macOS job runs on the Intel image.** `macos-latest` points at the
  Apple Silicon image, and the hosted arm64 macOS capacity is currently so
  constrained that a job waiting for one is cancelled after fifteen minutes
  with *"The job was not acquired by Runner of type hosted even after
  multiple attempts"*. The leg now runs on `macos-26-intel`, which is a
  separate, healthy pool. The test suite is architecture-independent; the
  architecture-specific parts of the macOS build live in
  `build/scripts/build_macos.py`.
- **The workflow actions run on Node.js 24.** The pinned v4 and v5 majors run
  on Node.js 20, which the hosted runners no longer support; they are forced
  onto Node.js 24 and report a deprecation warning on every run. The v6
  majors of the same actions run on Node.js 24 natively.
- The PEP 639 licence metadata (`LicenseRef-Proprietary` plus the bundled
  `LICENSE` file) replaces the deprecated `license = { text = … }` table.

### Fixed

- **The bundle purity audit no longer depends on the `file` command.** The
  audit asked `file(1)` what every binary in the bundle was, and `file` is
  not installed on a Windows build host. Every binary therefore came back
  undescribed, the gate had nothing to check, and a bundle carrying foreign
  binaries passed. The audit now reads the PE, ELF and Mach-O headers itself
  and decides from those, so the gate means the same thing on every host.
  The paths it reports use POSIX separators, so a message reads the same
  everywhere.
- **The bridge serves JavaScript with a usable content type.** The type of
  a static asset was guessed from the platform's MIME registry, and on
  Windows that registry maps `.js` to `text/plain`, which a browser refuses
  to execute as a module. The bridge now carries its own table for the
  assets the interface is built from.
- **Opening a folder on macOS opens the folder.** The "reveal in folder"
  helper passed no path at all to `open` when it was asked for a folder, so
  Finder opened its home directory instead of the downloads.
- The FFmpeg capability probe no longer depends on the host machine having
  FFprobe installed: the test that covers the Western-locale decode supplies
  both tools itself, so it can no longer fail for a reason that has nothing
  to do with the decoding.
- **The JavaScript-runtime test doubles now run on Windows.** The doubles
  were POSIX shell scripts written without a file extension, so a Windows
  runner could neither start them nor find them on `PATH`, and ten tests
  failed there for that reason alone. They are now written for the platform
  they run on, and the engine's version probe reads the version they record.
  The path assertions compare resolved paths, because the engine reports the
  resolved executable.
- **The tests that need a symlink say so when they cannot have one.** Two of
  them describe a macOS bundle layout, and Windows only lets a process that
  is not elevated create a symlink when the machine is in Developer Mode.
  They now skip themselves with an explanation instead of failing.
- **The application icon is looked for in the right format.** The window
  asked for `icon.png` on every platform, but the Windows build needs the
  `.ico` file; the icon was therefore missing from every Windows package.
- **The host architecture is recognised under every name it goes by.** The
  macOS build script accepted `x86_64` and `arm64` and nothing else, so it
  refused to start on a host that reports `AMD64` or `aarch64` — which is
  what Windows and Linux call the same two processors.

---

## [1.0.0] — 2026-12-06

The first public release. VyDrill is a local-first, cross-platform desktop
media acquisition and processing application: one React + TypeScript
interface over a pure-Python media engine, with a native desktop shell and an
Android build that share the same engine.

### Added

#### Desktop

- **One cross-platform application.** A native desktop shell built on
  `pywebview`, using the operating system's own web view — WebView2 on
  Windows, WKWebView on macOS, WebKitGTK on Linux. The same application is
  also fully usable in any modern browser on the same machine through its
  loopback bridge; both surfaces serve the same production frontend bundle
  and talk to the same engine.
- **A complete screen set** — Dashboard, Downloader, Stream, Playlist, Queue,
  Converter, Media Library, History, Settings, Diagnostics and Terms & Legal.
- **Integrated source search.** Type a title, channel or topic in the Stream
  screen and choose a result to inspect it in VyDrill's own player. Search
  runs locally through yt-dlp; it is not a web embed, so adverts, overlays
  and the source's own player UI stay out of it.
- **A player that survives navigation.** The Stream player stays mounted
  after it is opened, so changing screens and coming back keeps the same
  video, position, speed and engine session.
- **Picture-in-Picture**, using the standard API where the desktop web view
  provides it and WebKit's presentation-mode API as a fallback.
- **Music-only playback.** The engine selects the source's audio track and
  never downloads, decodes or writes a video stream.
- **Background playback**, on by default.
- **A persistent job queue** with pause, resume, cancel and retry — and a
  delete that removes the job's record, outputs and library entries while
  leaving the downloaded file exactly where it is.
- **A searchable media library** with open, reveal and remove.
- **A diagnostics screen** that reports binary health, the JavaScript runtime
  and challenge solver, and the FFmpeg capabilities — exportable as a
  support bundle.
- **Light, dark and system themes**, driven by semantic tokens so both modes
  stay in lockstep. The mode is persisted locally.

#### Media engine

- **yt-dlp** as the source adapter, with **yt-dlp-ejs** as the JavaScript
  challenge solver.
- **A JavaScript runtime** — Deno, Node.js 22+, Bun or QuickJS — detected and
  used where a source answers with a challenge page. The runtime and the
  solver are reported separately, because a machine can have one without the
  other.
- **FFmpeg and FFprobe** for probing, conversion, remuxing and audio
  extraction.
- **SQLite persistence** in WAL mode for job state, metadata, settings and
  the library index. Media binaries are never stored in the database.
- **An in-app updater** for yt-dlp and FFmpeg that only ever touches
  VyDrill's own environment.
- **Playlist downloads** with per-item selection.
- **Long-title handling.** File names are measured in bytes, not characters,
  with room reserved for the suffixes yt-dlp and FFmpeg append while a
  transfer is in flight.

#### Android

- **Two applications**, built from the same sources as the desktop one:
  **VyDrill** (the whole application) and **VyDrill YouTube**
  (`com.vydrill.youtube`, a player for YouTube alone). They install side by
  side.
- **A music studio** in the YouTube player — a DJ desk with speed, key lock,
  beat sync, loop, cue points, crossfade, equaliser, filters and master
  level; track analysis into tempo, key, chords, melody and timbre; and a
  practice room with ear, rhythm and vocal training.
- **Android API 21 and newer.** The interface is served to Chromium 111 and
  newer in the modern build; a compatibility bundle, rewritten at build time
  for Chromium 37, serves Android 5 and 6. The build fails if any grid,
  `gap` or container query survives the rewrite.
- **Scoped-storage export**, native document pickers, clipboard access,
  file open and share, Picture-in-Picture and foreground playback.
- Per-architecture and universal APKs.

#### Distribution

- **Self-contained desktop installers** — no system Python required on the
  target machine:
  - Linux `amd64` and `i386` — `.deb` and portable `.tar.xz`
  - Windows `amd64` and `i386` — `.msi` and portable `.tar.xz`
  - macOS `amd64` and `arm64` — `.app` and `.dmg` (build documented, run on a
    macOS host with a Developer ID certificate)
- **Signature verification.** `.deb` packages carry a `dpkg-sig` signature,
  `.tar.xz` archives have a detached GPG signature, and `.msi` packages carry
  an Authenticode signature with an RFC 3161 timestamp. The public GPG key is
  published at `certs/vydrill-release-signing-key.asc`.
- **A platform- and architecture-purity gate** (`build/scripts/bundle_audit.py`)
  that rejects a bundle carrying a foreign binary before it is packaged and
  signed.

### Fixed

#### The red-error surface on Windows

Every finished download showed a red error row in the job list, and the red
*Failed* counter on the dashboard grew — while the functions worked and the
file was on disk. There were three causes, all fixed and shipped:

- **FFprobe's UTF-8 JSON was decoded with the Windows locale codec.** A
  captured pipe is not a console and has no locale; with `text=True` the
  reader thread raised `UnicodeDecodeError` on a `cp1252` machine, the
  captured output arrived empty, and every job was then reported as *"Output
  has no media stream"*. The shared helper
  `backend/vydrill_engine/platform/text_output.py` now names the encoding of
  every captured stream explicitly, and the IPC sidecar frames are UTF-8 as
  well.
- **The JavaScript challenge solver was missing.** `yt-dlp-ejs` is now a
  dependency and ships inside every build.
- **No JavaScript runtime was available.** A QuickJS-NG runtime is now
  bundled, so a machine with no Node.js, Deno or Bun can still solve a
  challenge.

#### Architecture detection

- `detect_arch()` reported the **kernel** architecture. It now reports the
  **process** architecture, so a 32-bit process on a 64-bit kernel is
  correctly identified as `i386`.
- The 32-bit Windows build no longer picks the 64-bit WebView2 runtime. The
  architecture is read from the process (the width of a pointer), and
  `platform.machine()` is no longer consulted at all.
- Each Windows bundle now ships only its own `WebView2Loader.dll`; a loader
  of the wrong architecture cannot be loaded and was a load-order hazard.

#### Packaging

- Foreign binaries are no longer packaged: the Windows WebView2 loaders and
  the Android interop assemblies are pruned from Linux bundles, and the
  64-bit `ClrLoader.dll` is pruned from the 32-bit Windows bundle.
- A truncated `.tar.xz` can no longer be shipped. The build runs `xz -t` on
  the finished archive and the signer runs it again before signing anything —
  signing a damaged artefact would produce a *valid signature over a broken
  payload*, which is worse than an unsigned one.
- Multi-threaded compression (`XZ_DEFAULTS="-T0"`) cut the largest archive
  from about ten minutes to under three on a twelve-core host.

### Changed

- **The Tauri/Rust host was retired.** VyDrill is now a single pure-Python
  application with no Rust toolchain, no native compiler step and no sidecar
  process. The retired host has been removed from the tree entirely and is
  not part of any build.
- The Linux and Windows bundles are pruned and re-audited for platform
  purity.

### Known limitations

- The macOS `.app` and `.dmg` artefacts require a macOS host with a Developer
  ID Application certificate and a `notarytool` keychain profile. The build
  driver is hardened and ready; the artefacts are not yet published.
- The embedded WebView2 view cannot be exercised under Wine — Microsoft's own
  `msedgewebview2.exe` crashes inside Wine 9.0 before any VyDrill code runs.
  The application detects this and falls back to the system browser.
- The Windows `i386` `.deb` needs the i386 GTK and WebKitGTK dependency
  packages on the target machine.
- The release certificates currently in use are **self-signed test
  certificates**. They prove the signing and verification pipeline works;
  they do not chain to a public certificate authority.

---

[Unreleased]: https://github.com/open-source-development/VyDrill/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/open-source-development/VyDrill/releases/tag/v1.0.0

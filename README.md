<div align="center">

<img src="docs/logo-light.png" alt="VyDrill" height="88" />

# VyDrill

### From Stream to Storage

**A local-first, cross-platform desktop application for acquiring, converting
and organising media — with a native window on Windows, Linux and macOS, and
a full build on Android.**

[![CI](https://github.com/open-source-development/VyDrill/actions/workflows/ci.yml/badge.svg)](https://github.com/open-source-development/VyDrill/actions/workflows/ci.yml)
[![CI (macOS)](https://github.com/open-source-development/VyDrill/actions/workflows/ci-macos.yml/badge.svg)](https://github.com/open-source-development/VyDrill/actions/workflows/ci-macos.yml)
[![Release](https://img.shields.io/github/v/release/open-source-development/VyDrill?label=release&color=blue)](https://github.com/open-source-development/VyDrill/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/open-source-development/VyDrill/total?label=downloads&color=blue)](https://github.com/open-source-development/VyDrill/releases)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue?logo=python&logoColor=white)](https://www.python.org/)
[![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS%20%7C%20Android-lightgrey?logo=android)](https://github.com/open-source-development/VyDrill/releases)
[![Licence](https://img.shields.io/badge/licence-Educational%20Use%20License-orange)](LICENSE)
[![No telemetry](https://img.shields.io/badge/telemetry-none-brightgreen)](SECURITY.md)

</div>

---

## Screenshots

VyDrill ships a light and a dark theme that are driven by the same semantic
tokens, so both modes stay in lockstep. The mode follows the operating system
by default and can be pinned in the application.

<div align="center">

<table>
<tr>
<td width="50%"><img src="docs/screenshots/dashboard-light.png" alt="VyDrill Dashboard — light theme" /></td>
<td width="50%"><img src="docs/screenshots/dashboard-dark.png" alt="VyDrill Dashboard — dark theme" /></td>
</tr>
<tr>
<td align="center"><b>Dashboard — light</b></td>
<td align="center"><b>Dashboard — dark</b></td>
</tr>
</table>

<table>
<tr>
<td width="50%"><img src="docs/screenshots/downloader-light.png" alt="VyDrill Downloader — light theme" /></td>
<td width="50%"><img src="docs/screenshots/downloader-dark.png" alt="VyDrill Downloader — dark theme" /></td>
</tr>
<tr>
<td align="center"><b>Downloader — light</b></td>
<td align="center"><b>Downloader — dark</b></td>
</tr>
</table>

<table>
<tr>
<td width="50%"><img src="docs/screenshots/stream-light.png" alt="VyDrill Stream — light theme" /></td>
<td width="50%"><img src="docs/screenshots/stream-dark.png" alt="VyDrill Stream — dark theme" /></td>
</tr>
<tr>
<td align="center"><b>Stream — light</b></td>
<td align="center"><b>Stream — dark</b></td>
</tr>
</table>

<table>
<tr>
<td width="50%"><img src="docs/screenshots/library-light.png" alt="VyDrill Media Library — light theme" /></td>
<td width="50%"><img src="docs/screenshots/library-dark.png" alt="VyDrill Media Library — dark theme" /></td>
</tr>
<tr>
<td align="center"><b>Media Library — light</b></td>
<td align="center"><b>Media Library — dark</b></td>
</tr>
</table>

</div>

More screens: [Settings](docs/screenshots/settings-light.png) ·
[Diagnostics](docs/screenshots/diagnostics-light.png)

---

## What VyDrill is

VyDrill is a media **workflow manager**, not a thin download button.

It inspects permitted media sources, exposes the formats and qualities that
are genuinely available, manages persistent download and conversion jobs,
processes media through FFmpeg, and organises completed files into a
searchable local library.

It downloads from **any site yt-dlp supports**, in **any format the source
offers**, including full playlists. The Stream screen also has **integrated
YouTube search**, while pasted URLs keep working exactly as before. VyDrill
**streams** any source straight away, without the adverts, overlays and
tracking a web player brings with it.

Everything happens **on your machine**. There is no account, no cloud
service, no telemetry and no analytics. Your URLs, your metadata and your
files never leave the computer.

> **Legal boundary.** VyDrill only retrieves content where the user owns it,
> has permission, or the source explicitly authorises downloading. It does
> **not** bypass DRM, paywalls, authentication controls, access restrictions
> or any technical protection measure. See [SECURITY.md](SECURITY.md).

---

## Features

| | Feature | What it does |
| - | ------- | ------------ |
| **Source** | Universal adapter | Every site yt-dlp supports, in every format the source offers |
| | Integrated search | Find a video by title, channel or topic and inspect it in VyDrill's own player |
| | Playlist download | A whole playlist, with per-item selection |
| | Format inspection | The real formats and qualities, with the size of each one |
| **Transfer** | Persistent queue | Pause, resume, cancel and retry — jobs survive a restart |
| | Verified output | A job is only marked complete after the file exists, is non-empty and is probe-readable |
| | Safe naming | File names measured in **bytes**, with room reserved for the suffixes appended in flight |
| **Playback** | Built-in player | Background playback, Picture-in-Picture, music-only audio and playlist continuation |
| | No web-player clutter | No adverts, no overlays, no tracking — the source is fetched directly |
| **Processing** | FFmpeg pipeline | Transcode, remux or extract audio |
| | Output verification | The result is probed and checked against the expected streams and duration |
| **Library** | Searchable index | Open, reveal or remove everything you have downloaded |
| | Non-destructive delete | Removing a record never touches the file on disk |
| **Interface** | Light / dark / system | One set of semantic tokens drives both themes |
| | Responsive layout | A compact navigation rail on small windows; the supported minimum is 800 × 600 |
| | Native and browser | A native window, or the same application in a local browser on the same machine |
| **Diagnostics** | Health and support | Binary health, JavaScript runtime and solver, FFmpeg capabilities — exportable as a support bundle |
| **Privacy** | Local only | No account, no cloud, no telemetry, no analytics |

---

## Install

### Desktop — self-contained installers

The desktop installers bundle the Python runtime, every dependency, the
JavaScript runtime, the challenge solver and FFmpeg. **No system Python is
required on the target machine.**

Download them from the **[v1.0.0 release](https://github.com/open-source-development/VyDrill/releases/tag/v1.0.0)**.
The artefacts are attached to the release rather than committed to the
repository, because the largest installer is over 600 MB and GitHub caps a
git blob at 100 MB.

| Platform | Architecture | Package | Install |
| -------- | ------------ | ------- | ------- |
| Linux | x86_64 | `vydrill-1.0.0-linux-amd64.deb` | `sudo dpkg -i vydrill-1.0.0-linux-amd64.deb` |
| Linux | x86_64 | `vydrill-1.0.0-linux-amd64.tar.xz` | `tar -xJf vydrill-1.0.0-linux-amd64.tar.xz && ./vydrill-1.0.0-linux-amd64/vydrill` |
| Linux | i386 | `vydrill-1.0.0-linux-i386.deb` | `sudo dpkg -i vydrill-1.0.0-linux-i386.deb` |
| Linux | i386 | `vydrill-1.0.0-linux-i386.tar.xz` | `tar -xJf vydrill-1.0.0-linux-i386.tar.xz && ./vydrill-1.0.0-linux-i386/vydrill` |
| Windows | x64 | `vydrill-1.0.0-windows-amd64.msi` | Double-click, or `msiexec /i vydrill-1.0.0-windows-amd64.msi` |
| Windows | x64 | `vydrill-1.0.0-windows-amd64.tar.xz` | Extract, then run `vydrill.exe` |
| Windows | x86 | `vydrill-1.0.0-windows-i386.msi` | Double-click, or `msiexec /i vydrill-1.0.0-windows-i386.msi` |
| Windows | x86 | `vydrill-1.0.0-windows-i386.tar.xz` | Extract, then run `vydrill.exe` |

The `.deb` packages install to `/opt/vydrill` and create a `vydrill`
launcher in `/usr/bin`. The `.msi` packages install to
`C:\Program Files\VyDrill`.

> **32-bit Linux** needs the i386 GTK and WebKitGTK dependency packages on
> the target machine. The 32-bit Windows build is complete on its own.

### Android

| Application | Package | Architectures |
| ----------- | ------- | ------------- |
| **VyDrill** — the whole application | `com.vydrill.mobile` | `arm64-v8a`, `armeabi-v7a`, `x86`, `x86_64` |
| **VyDrill YouTube** — a player for YouTube alone, with the music studio | `com.vydrill.youtube` | `arm64-v8a`, `armeabi-v7a`, `x86`, `x86_64` |

Android **API 21 and newer** (Android 5.0 and up). The two applications
install side by side rather than replacing each other.

Each application is published as a universal APK that carries all four
architectures, plus a per-architecture APK for `arm64-v8a` and
`armeabi-v7a` for anyone who prefers the smaller download. All of them are
signed with the same release key, so the universal and the split builds
upgrade each other without an uninstall.

The APKs are attached to the
**[v1.0.0 release](https://github.com/open-source-development/VyDrill/releases/tag/v1.0.0)**
as `VyDrill-1.0.0-universal.apk`, `VyDrill-1.0.0-arm64-v8a.apk` and
`VyDrill-1.0.0-armeabi-v7a.apk`, plus the matching `VyDrill-YouTube-*`
builds. `VyDrill.apk` and `VyDrill-YouTube.apk` are published under a stable
name for anyone who wants a download URL that does not change between
releases.

### From source

Python 3.11 or newer is the only requirement. The launcher creates the
environment, installs the dependencies and starts the application:

```bash
git clone https://github.com/open-source-development/VyDrill.git
cd VyDrill

# Windows
run.bat

# macOS / Linux
./run.sh
```

The first run downloads the dependencies; every later run starts straight
away. `./run.sh --setup-only` sets the machine up without starting anything.

The same application can also be served to any modern browser on the same
machine:

```bash
./run.sh --browser        # open it in the default browser
vydrill --port 43377      # bind a known port on the loopback interface
```

#### If the script will not start

| What you see | What it means | What to do |
| ------------ | ------------- | ---------- |
| `Permission denied` | The copy of `run.sh` lost its executable bit — a zip download or a copy from a Windows machine does that | `sh run.sh` |
| `launcher.py not found` | `run.sh` was separated from the project | Run it from the project root, where `launcher.py` sits next to it |
| `VyDrill needs Python 3.11 or newer` | The machine's Python is too old | Install a newer Python, or point `VIRTUAL_ENV` at one |
| `No graphical display was found` | The machine has no desktop (a server, a container, a plain SSH session) | `./run.sh --browser` |
| `VyDrill is already running` | An earlier copy is still alive | Close it in the taskbar, or stop the leftover process |

`sh run.sh`, `bash run.sh` and `./run.sh` are all accepted, and the script
works from any folder.

### macOS

The macOS `.app` and `.dmg` artefacts are produced by
`build/scripts/build_macos.py`, which signs every Mach-O in the bundle,
notarizes the disk image and staples the ticket. The build needs a macOS
host with a **Developer ID Application** certificate and a `notarytool`
keychain profile. The full runbook is in
[BUILD_MACOS_RUNBOOK.md](BUILD_MACOS_RUNBOOK.md).

---

## Verify your download

Every released artefact is signed, and a single signed manifest covers all
of them.

| Format | Signature | Verify with |
| ------ | --------- | ----------- |
| `.deb` | `dpkg-sig` (GPG), embedded in the package | `dpkg-sig --verify vydrill-1.0.0-linux-amd64.deb` |
| `.tar.xz` | GPG detached, armored | `gpg --verify vydrill-1.0.0-linux-amd64.tar.xz.asc vydrill-1.0.0-linux-amd64.tar.xz` |
| `.msi` | Authenticode with an RFC 3161 timestamp | `osslsigncode verify -CAfile certs/codesign.crt -in vydrill-1.0.0-windows-amd64.msi` |
| Every artefact | `SHA256SUMS` + `SHA256SUMS.asc` | `sha256sum -c SHA256SUMS` |

The **public** GPG key is published in this repository at
[`certs/vydrill-release-signing-key.asc`](certs/vydrill-release-signing-key.asc)
(fingerprint `0D1EA4C6C04EA311D9EFEE451600BAA9C673E1A4`):

```bash
gpg --import certs/vydrill-release-signing-key.asc
gpg --verify SHA256SUMS.asc SHA256SUMS
sha256sum -c SHA256SUMS
```

> **Note on the signing certificates.** The release certificates currently in
> use are **self-signed test certificates**. They prove that the signing and
> verification pipeline works end to end; they do **not** chain to a public
> certificate authority, so Windows SmartScreen will still warn on first
> run. A production release signed with a publicly trusted certificate is
> part of the roadmap.

---

## Architecture

```text
┌──────────────────────────────────────────────────────────────┐
│  React + TypeScript  (apps/desktop/frontend)                │
│  light / dark / system themes · semantic design tokens       │
└───────────────────────────┬──────────────────────────────────┘
                            │  fetch('/api/v1/<command>')
                            │  EventSource('/api/v1/events')
┌───────────────────────────▼──────────────────────────────────┐
│  Desktop shell  (apps/desktop/shell/vydrill_desktop)         │
│  native window / local browsers · loopback bridge · assets    │
└───────────────────────────┬──────────────────────────────────┘
                            │  handle_message(request) → response
┌───────────────────────────▼──────────────────────────────────┐
│  Media engine  (backend/vydrill_engine)                      │
│  adapters · queue · SQLite · FFmpeg · diagnostics             │
└──────────────────────────────────────────────────────────────┘
```

| Layer | Technology |
| ----- | ---------- |
| Desktop shell | Pure Python (`pywebview`) — a native window; the same bridge also serves local browsers |
| Frontend | React + TypeScript + Tailwind CSS |
| Media engine | Python 3.11+ |
| Processing | FFmpeg + FFprobe, resolved at runtime or bundled |
| Persistence | SQLite (stdlib `sqlite3`, WAL mode) |
| IPC | Loopback HTTP + server-sent events, over a versioned, allowlisted engine contract |
| Android | The same engine and the same frontend bundle, built with `python-for-android` |

The engine is composed **in-process** by the shell — there is no sidecar and
no Rust host.

The full architecture — the job state machine, the format catalogue, the
command surface, the media pipeline, the security model and the error
taxonomy — is documented in
**[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**. The source files cite its
section numbers directly, so a reader can move from a line of code to the
design that explains it.

The loopback bridge binds to `127.0.0.1` and validates the `Host` and
`Origin` headers. A direct local browser GET of the plain root URL — for
example `http://127.0.0.1:43377/` — serves the real application and installs
a private per-session `HttpOnly`, `SameSite=Strict` cookie. There is no mock
backend, hosted service or separate browser build: the browser and the native
window are two surfaces of the same production application and the same local
Python engine.

---

## Repository layout

```text
VyDrill/
├── apps/
│   ├── desktop/
│   │   ├── frontend/          React + TypeScript interface
│   │   └── shell/             pure-Python desktop shell, bridge and window
│   └── Mobile_apk/            the Android build (python-for-android)
├── backend/
│   ├── vydrill_engine/        the media engine
│   └── tests/                 the engine's tests
├── build/
│   ├── scripts/               build, verify, package and sign
│   └── windows_prep/          the Windows build preparation guide
├── certs/                     the PUBLIC release keys only
├── docs/                      architecture, build documentation and screenshots
├── scripts/                   signing, manifest and platform preparation
├── tools/ffmpeg/              FFmpeg manifests and licences
├── .github/                   CI, issue templates and the pull request template
└── pyproject.toml             the single distribution definition
```

The retired Tauri/Rust host and its sidecar build were removed from the tree
before the first public release; the pure-Python shell is the only desktop
host.

---

## Development

### Prerequisites

| Component | Version | Linux install |
| --------- | ------- | ------------- |
| Python | ≥ 3.11 | `sudo apt install python3-venv python3-dev` |
| Node.js | ≥ 20 | <https://nodejs.org> |
| Webview runtime (Linux) | — | `sudo apt install libwebkit2gtk-4.1-0 gir1.2-webkit2-4.1 gir1.2-javascriptcoregtk-4.1 gir1.2-gtk-3.0 python3-gi python3-gi-cairo` |
| Git | any | `sudo apt install git` |

The WebKitGTK runtime has two halves, installed by two different packages:
the shared libraries (`libwebkit2gtk-4.1-0`) and the GObject-introspection
typelibs (`gir1.2-webkit2-4.1`, `gir1.2-javascriptcoregtk-4.1`). The
libraries alone are not enough — without the typelibs the window cannot be
opened.

On Linux the GTK bindings live in the **system** Python's package directory,
which a virtual environment does not see by default:

```bash
python3 -m venv --system-site-packages backend/.venv
```

No Rust toolchain is needed. No native compiler step is needed for the
application itself.

### Set up

```bash
# 1. The engine and the shell
python3 -m venv --system-site-packages backend/.venv
source backend/.venv/bin/activate
pip install -e ".[dev,ffmpeg]"
pip install "yt-dlp-ejs>=0.8.0"        # the JavaScript challenge solver

# 2. The interface
npm --prefix apps/desktop/frontend ci
npm --prefix apps/desktop/frontend run build
python build/scripts/build_ui.py

# 3. Run it
vydrill
```

### Test

```bash
pytest                                              # the engine and the shell
ruff check .                                        # lint
mypy                                                # types
npm --prefix apps/desktop/frontend run lint         # ESLint
npm --prefix apps/desktop/frontend run typecheck    # TypeScript
npm --prefix apps/desktop/frontend test             # Vitest
```

### Build

```bash
# The Python wheel, the source distribution and the portable bundle
python build/scripts/build_distribution.py

# The desktop installers
python build/scripts/build_installers.py --arch amd64     # Linux
python build/scripts/build_windows.py --arch amd64        # Windows
python build/scripts/build_macos.py --arch arm64          # macOS
```

Every finished artefact is put through the same gates before it can be
published:

| Gate | What it proves |
| ---- | -------------- |
| `build/scripts/bundle_audit.py` | No foreign binary, no wrong-architecture binary |
| `build/scripts/verify_bundle_health.py` | The JS runtime, the challenge solver and FFmpeg all resolve from inside the bundle |
| `build/scripts/run_bundle_job.py` | The bundle launches exactly as a user launches it and completes a real download |
| `build/scripts/verify_installers.sh` | The whole structural sweep over the release directory |
| `build/scripts/verify_windows_bundle.ps1` | One command on a real Windows 10/11 machine — no Python needed |

See [BUILD_INSTALLERS.md](BUILD_INSTALLERS.md) for the full build and
verification documentation, and [BUILD_STATUS.md](BUILD_STATUS.md) for the
per-artefact verification results.

---

## Release status

| Artefact | Platform | Architecture | Status |
| -------- | -------- | ------------ | ------ |
| `.deb` | Linux | x86_64 | Built, signed, verified |
| `.deb` | Linux | i386 | Built, signed, verified |
| `.tar.xz` | Linux | x86_64 | Built, signed, verified |
| `.tar.xz` | Linux | i386 | Built, signed, verified |
| `.msi` | Windows | x64 | Built, signed, installed and verified |
| `.msi` | Windows | x86 | Built, signed, installed and verified |
| `.tar.xz` | Windows | x64 | Built, signed, verified |
| `.tar.xz` | Windows | x86 | Built, signed, verified |
| `.app` / `.dmg` | macOS | x86_64 | Build ready — needs a macOS host with a Developer ID certificate |
| `.app` / `.dmg` | macOS | arm64 | Build ready — needs a macOS host with a Developer ID certificate |
| `.apk` | Android | universal + arm64-v8a + armeabi-v7a | Built, signed |
| `.apk` | Android (YouTube) | universal + arm64-v8a + armeabi-v7a | Built, signed |

The Windows `.msi` packages were **installed** into a clean prefix and the
*installed* tree — not the staging directory — was then used to complete a
real download job. All eight Linux and Windows bundles completed a real
end-to-end job from the shipped file.

Every artefact listed above is attached to the **GitHub Release** rather
than committed to the repository: the largest one is over 600 MB, which is
past GitHub's limit for a git blob. The release also carries a signed
`SHA256SUMS` manifest covering all of them.

---

## Support and contact

There is a person behind VyDrill, and this is how to reach them:

| For | Write to |
| --- | --- |
| A fault, or something that does not work | **osdev.admin@gmail.com** — attach the bundle exported from the Diagnostics screen |
| A question about the licence or the terms | **osdev.admin@gmail.com** — the "Terms & Legal" screen has the same address |
| Permission to use VyDrill commercially | **osdev.admin@gmail.com** — permission is given in writing, per use |
| A suggestion, a translation or a patch | **osdev.admin@gmail.com**, or open a pull request |

No account is needed and no telemetry is sent — a plain email is all. The
address is shown on the Terms & Legal screen and on the Diagnostics screen,
where support is actually being offered.

---

## Legal

### The licence

VyDrill is licensed under the terms in [LICENSE](LICENSE) — the **VyDrill
Educational Use Licence**. It is **not** an OSI-approved open-source licence:
it grants you the right to install, run, study and evaluate the application,
and it reserves every other right to the developer. Please read it before
you use or redistribute anything here.

### FFmpeg

FFmpeg is licensed separately. The default build is **LGPL-3.0-or-later** and
contains no GPL and no nonfree components. H.264/H.265 *encoding* is not
included, because `libx264`/`libx265` are GPL; downloading, merging, remuxing
and audio extraction are unaffected.

Users who need H.264/H.265 encoding can point VyDrill at their own FFmpeg
build through the `user_ffmpeg_path` setting, or a GPL build can be produced
with `build/scripts/build-ffmpeg.sh --gpl`.

See [`tools/ffmpeg/licenses/THIRD_PARTY_NOTICES.md`](tools/ffmpeg/licenses/THIRD_PARTY_NOTICES.md)
and [`docs/THIRD_PARTY_NOTICES.md`](docs/THIRD_PARTY_NOTICES.md).

---

## Contributing

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) for the
setup, the test commands, the conventions and what a pull request is
expected to contain. By opening one you accept the licence terms for your
contribution.

Please read the [Code of Conduct](CODE_OF_CONDUCT.md) first.

## Security

Please do **not** open a public issue for a security problem. The private
reporting process, the threat model and the privacy guarantees are in
[SECURITY.md](SECURITY.md).

## Licence

[VyDrill Educational Use Licence](LICENSE) — © 2026 Sandeep Lohani.

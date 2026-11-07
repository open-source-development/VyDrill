# VyDrill

**From Stream to Storage**

A local-first, cross-platform desktop media acquisition and processing utility
for Windows, Linux and macOS.

VyDrill is a media *workflow manager*, not a thin download button. It inspects
permitted media sources, exposes the formats and qualities that are genuinely
available, manages persistent download / conversion jobs, processes media
through FFmpeg, and organises completed files into a searchable local library.

It downloads from **any site yt-dlp supports**, in **any format the source
offers**, including full playlists.

> **Legal boundary.** VyDrill only retrieves content where the user owns it, has
> permission, or the source explicitly authorises downloading. It does **not**
> bypass DRM, paywalls, authentication controls, access restrictions or any
> technical protection measure. See `docs/SECURITY.md`.

---

## One application, every operating system

VyDrill ships **one** distribution. There is no `.deb`, no `.exe` installer, no
`.pkg` and no `.apk`. The same files run on Windows, macOS and Linux.

| Artefact | How to use it |
| -------- | ------------- |
| `vydrill-1.0.0-py3-none-any.whl` | `pip install` it, then run `vydrill` |
| `vydrill-1.0.0.tar.gz` | The source distribution, for packagers and auditing |
| `vydrill-1.0.0-portable.zip` | Run it with no installation at all: `./vydrill` or `python vydrill.pyz` |

The interface opens in the operating system's own webview — WebView2 on
Windows, WKWebView on macOS, WebKitGTK on Linux — and falls back to the
default browser when no webview is available.

---

## Architecture

```
┌──────────────────────────────────────────────────────────────┐
│  React + TypeScript  (apps/desktop/frontend)                │
│  dark / light / system themes · shadcn-style primitives      │
└───────────────────────────┬──────────────────────────────────┘
                            │  fetch('/api/v1/<command>')
                            │  EventSource('/api/v1/events')
┌───────────────────────────▼──────────────────────────────────┐
│  Desktop shell  (apps/desktop/shell/vydrill_desktop)         │
│  pywebview window · loopback bridge · token · static assets   │
└───────────────────────────┬──────────────────────────────────┘
                            │  handle_message(request) → response
┌───────────────────────────▼──────────────────────────────────┐
│  Media engine  (backend/vydrill_engine)                      │
│  adapters · queue · SQLite · FFmpeg · diagnostics             │
└──────────────────────────────────────────────────────────────┘
```

| Layer | Technology |
| ----- | ---------- |
| Desktop shell | Pure Python (`pywebview`), with a browser fallback |
| Frontend | React + TypeScript + Tailwind CSS |
| Media engine | Python 3.11+ |
| Processing | FFmpeg + FFprobe, resolved at runtime |
| Persistence | SQLite (stdlib `sqlite3`) |
| IPC | Loopback HTTP + server-sent events, over a versioned engine contract |

The engine is composed **in-process** by the shell — there is no sidecar, no
Rust host and no frozen executable.

See `docs/ARCHITECTURE.md` for the controlling product baseline and
`CHANGELOG.md` for the decision log.

---

## Repository layout

```
VyDrill/
├── apps/desktop/frontend/      # React + TypeScript interface
├── apps/desktop/shell/         # the pure-Python desktop shell
├── apps/desktop/legacy/        # the retired Tauri host — reference only
├── backend/vydrill_engine/     # the media engine
├── backend/tests/              # the engine's tests
├── build/scripts/              # build_ui.py, build_distribution.py
├── build/legacy/               # the retired PyInstaller sidecar build
├── tools/ffmpeg/               # FFmpeg manifests and licences
├── docs/                       # SRS, TDD, IPC contracts, security, build docs
└── pyproject.toml              # the single distribution definition
```

---

## Prerequisites

### Runtime

| Component | Notes |
| --------- | ----- |
| Python 3.11+ | The application itself |
| `yt-dlp`, `yt-dlp-ejs`, `pywebview` | Installed automatically with the wheel |
| FFmpeg + FFprobe | **Optional** — provisioned automatically, or use your own |
| A JavaScript runtime | **Optional** — needed by some sites (see below) |

FFmpeg is resolved in this order: your own path → the `static-ffmpeg` wheel →
the repository's development binaries → the system `PATH`. Install the
provisioning wheel with `pip install "vydrill[ffmpeg]"`.

Some sites — YouTube among them — answer with a JavaScript challenge page
that has to be solved before the real formats can be listed. VyDrill uses a
JavaScript engine that is **already installed** on your machine (Deno,
Node.js 22 or newer, Bun or QuickJS) and never installs one for you. The
Settings screen shows which engine was found; you can point it at another
one. Without an engine VyDrill still works — only those sites are affected.

### Development

| Component | Version | Linux install |
| --------- | ------- | ------------- |
| Python | ≥ 3.11 | `sudo apt install python3-venv python3-dev` |
| Node.js | ≥ 20 | https://nodejs.org |
| Webview runtime (Linux) | — | `sudo apt install libwebkit2gtk-4.1-0` |
| Git | any | `sudo apt install git` |

No Rust toolchain is needed. No native compiler step is needed.

---

## Quick start

### Install and run

```bash
pip install vydrill
vydrill
```

### Develop

```bash
# 1. The engine and the shell
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 2. The interface
npm --prefix apps/desktop/frontend ci
npm --prefix apps/desktop/frontend run build
python build/scripts/build_ui.py

# 3. Run it
vydrill
```

`vydrill --browser` opens the interface in the default browser instead of a
native window. `vydrill --no-window` starts the service without any interface,
which is what the smoke test uses.

### Test

```bash
pytest                                              # the engine and the shell
npm --prefix apps/desktop/frontend run lint         # ESLint
npm --prefix apps/desktop/frontend run typecheck    # TypeScript
npm --prefix apps/desktop/frontend test             # Vitest, including the live-engine test
```

### Build the distribution

```bash
python build/scripts/build_distribution.py
```

This produces the wheel, the source distribution and the portable bundle in
`dist/`. See `BUILD_INSTALLERS.md`.

---

## Legal

VyDrill is licensed under the terms in `LICENSE`. FFmpeg is licensed separately.
The default build is **LGPL-3.0-or-later** and contains no GPL and no nonfree
components. H.264/H.265 *encoding* is not included, because `libx264`/`libx265`
are GPL; downloading, merging, remuxing and audio extraction are unaffected.
Users who need H.264/H.265 encoding can point VyDrill at their own FFmpeg build
via the `user_ffmpeg_path` setting, or a GPL build can be produced with
`build/scripts/build-ffmpeg.sh --gpl`.

See `tools/ffmpeg/licenses/THIRD_PARTY_NOTICES.md` and
`docs/THIRD_PARTY_NOTICES.md`.

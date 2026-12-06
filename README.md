# VyDrill

**From Stream to Storage**

A local-first, cross-platform desktop media acquisition and processing utility
for Windows, Linux and macOS.

VyDrill is a media *workflow manager*, not a thin download button. It inspects
permitted media sources, exposes the formats and qualities that are genuinely
available, manages persistent download / conversion jobs, processes media
through FFmpeg, and organises completed files into a searchable local library.

It downloads from **any site yt-dlp supports**, in **any format the source
offers**, including full playlists. The Stream screen also has **integrated
YouTube search**, while pasted URLs keep working exactly as before. VyDrill
**streams** any source straight away, without the adverts, overlays and
tracking a web player brings with it.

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
| The project folder | Run `run.bat` on Windows or `./run.sh` on macOS/Linux — Python is all you need |
| `vydrill-1.0.0-py3-none-any.whl` | `pip install` it, then run `vydrill` |
| `vydrill-1.0.0.tar.gz` | The source distribution, for packagers and auditing |
| `vydrill-1.0.0-portable.zip` | Run it with no installation at all: `./vydrill` or `python vydrill.pyz` |

The interface opens in the operating system's own webview — WebView2 on
Windows, WKWebView on macOS, WebKitGTK on Linux. **VyDrill remains a native
desktop application**, and the exact same production interface is also fully
usable in any modern browser on the same machine through its loopback bridge.
This is not a separate browser edition: both surfaces use the same frontend
bundle, Python engine and bridge. The window carries the designed light/dark
logo as its icon, and every screen is signed `CodedBy:SandeepLohani` in the
bottom-right corner.

### On the phone

The Android build is a separate thing, and it is built from the same sources:
`apps/Mobile_apk/README.md` says how. Two applications come out of it.

* **VyDrill** — the whole application on the phone.
* **VyDrill YouTube** (`com.vydrill.youtube`) — a player for YouTube alone.
  It carries four screens: the player, the settings, the diagnostics and the
  terms. It installs beside the full application rather than replacing it.

The YouTube player also carries the **music studio** — the DJ desk, the
analysis of the track and the practice room described in `docs/MUSIC_STUDIO.md`. The
deck has the speed, the key lock, the beat sync, the loop, the cue points,
the crossfade, the equaliser, the filters and the master level; the studio
reads the track into its tempo, its key, its chords, its melody and the four
families of sound it is made of; the practice room has the ear training, the
rhythm training and the vocal practice. `docs/MUSIC_STUDIO.md` says how each
part works.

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
| Processing | FFmpeg + FFprobe, resolved at runtime |
| Persistence | SQLite (stdlib `sqlite3`) |
| IPC | Loopback HTTP + server-sent events, over a versioned engine contract |

The engine is composed **in-process** by the shell — there is no sidecar, no
Rust host and no frozen executable.

The loopback bridge remains bound to `127.0.0.1` and validates the `Host` and
`Origin` headers. A direct local browser GET of the plain root URL — for
example `http://127.0.0.1:43377/` — serves the real application and installs
a private per-session `HttpOnly`, `SameSite=Strict` cookie. Application
assets, commands, SSE events and media bytes require that cookie or the
explicit token. The native desktop window continues to work and may use its
tokenized opening URL. There is no mock backend, hosted or remote service,
or separate browser build: the browser and the native window are two surfaces
of the same production application and the same local Python engine.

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
that has to be solved before the real formats can be listed. That needs
**two** things:

| Half | What it is | Where it comes from |
| ---- | ---------- | ------------------- |
| The **runtime** | The JavaScript engine that executes the solver — Deno, Node.js 22+, Bun or QuickJS | Already installed on your machine; VyDrill never installs one for you |
| The **solver** | The solver scripts themselves | The `yt-dlp-ejs` distribution, which ships inside the wheel |

The Settings and Diagnostics screens show both halves separately, because a
machine can have one without the other. Without them the site answers with
**still images instead of a video**, and VyDrill says so in as many words
instead of passing yt-dlp's *"Only images are available for download"* through.

If the solver is missing, install it with:

```bash
pip install "yt-dlp-ejs>=0.8.0"
```

### Development

| Component | Version | Linux install |
| --------- | ------- | ------------- |
| Python | ≥ 3.11 | `sudo apt install python3-venv python3-dev` |
| Node.js | ≥ 20 | https://nodejs.org |
| Webview runtime (Linux) | — | `sudo apt install libwebkit2gtk-4.1-0 gir1.2-webkit2-4.1 gir1.2-javascriptcoregtk-4.1 gir1.2-gtk-3.0 python3-gi python3-gi-cairo` |
| Git | any | `sudo apt install git` |

The WebKitGTK runtime has two halves, and they are installed by two different
packages: the shared libraries (`libwebkit2gtk-4.1-0`) and the
GObject-introspection typelibs (`gir1.2-webkit2-4.1` and
`gir1.2-javascriptcoregtk-4.1`). The libraries alone are not enough — without
the typelibs the window cannot be opened, and the launcher says so by name.

On Linux the GTK bindings (`python3-gi`) live in the **system** Python's
package directory, which a virtual environment does not see by default:

```bash
python3 -m venv --system-site-packages backend/.venv
```

Without `--system-site-packages` the window cannot open, even on a machine
whose GTK is perfectly installed. VyDrill repairs this by itself — it adds
the system package directory to the path when the bindings are genuinely
missing — so a plain `python3 -m venv backend/.venv` also works. The launcher
creates its own environment with the system packages visible, so nothing has
to be done by hand.

No Rust toolchain is needed. No native compiler step is needed.

---

## Quick start

### Run it — Python is all you need

Download the project and run **one** file. It creates the virtual
environment, installs the dependencies and starts the application:

| Operating system | Command |
|---|---|
| Windows | `run.bat` |
| macOS / Linux | `./run.sh` |

```bash
./run.sh
```

That is the whole installation. Nothing is installed into your system Python,
the project may live anywhere on the disk, and **Node.js is not needed** — the
compiled interface ships with the project.

The first run downloads the dependencies; every later run starts straight
away. `./run.sh --setup-only` sets the machine up without starting anything,
and `./run.sh --force-install` installs the dependencies again.

### A project copied from another computer

A copy brings the old virtual environment with it, and that environment
belongs to the machine it was made on: its editable link points at the old
address, and its interpreter may be a Python that is not installed here any
more. `./run.sh` notices all of that and repairs it by itself — the
environment is rebuilt when it cannot run, and the application is installed
again when it cannot be imported from the folder it is in.

Nothing has to be deleted by hand, and nothing has to be installed by hand
either. If the environment is wanted from scratch, this is enough:

```bash
rm -rf .venv && ./run.sh
```

### When the window does not open

The native window needs the operating system's web-view runtime. On Ubuntu
that is the WebKitGTK package set:

```bash
sudo apt install libwebkit2gtk-4.1-0 gir1.2-webkit2-4.1 \
                 gir1.2-javascriptcoregtk-4.1 gir1.2-gtk-3.0 \
                 python3-gi python3-gi-cairo
```

The launcher checks for it before the window is opened and names the missing
half. Where the runtime cannot be installed, the very same application —
the same interface, the same engine, the same files — is available in a
browser on the same machine:

```bash
./run.sh --browser
```

### Install and run

```bash
pip install vydrill
vydrill
```

### Develop

```bash
# 1. The engine and the shell
python3 -m venv --system-site-packages backend/.venv
source backend/.venv/bin/activate
pip install -e ".[dev,ffmpeg]"
pip install "yt-dlp-ejs>=0.8.0"     # the YouTube challenge solver

# 2. The interface
npm --prefix apps/desktop/frontend ci
npm --prefix apps/desktop/frontend run build
python build/scripts/build_ui.py

# 3. Run it
vydrill
```

### Open the same app in a local browser

Choose a known port, then open the plain loopback URL in any modern browser
on the same machine:

```bash
vydrill --port 43377
```

```text
http://127.0.0.1:43377/
```

The native window opens as usual, and the browser receives the **full
production application** through the same bridge, engine, queue, files,
downloads, settings, clipboard and dialog commands. No token is needed in
the address bar; the root response installs the private session cookie used
by the application. This is one application and one frontend bundle, not a
browser preview or a second implementation.

`vydrill --no-window --port 43377` starts the same local service without a
native window when only browser access is wanted. `--no-window` is also what
the smoke test uses.

**Run one copy at a time.** Starting VyDrill again while it is already
running does not open a second window — it raises the window you already
have and exits. Every instance opens its window at the same place, so a
second window would hide the first and leave two engines writing to one
database.

### What the interface can do

| Screen | What it does |
| ------ | ------------ |
| **Downloader** | Paste a URL, pick any format the source offers, download it |
| **Stream** | Search YouTube or paste a URL, then play with background playback, native Picture-in-Picture, music-only audio and playlist continuation |
| **Playlist** | Download a whole playlist, with per-item selection |
| **Queue** | Pause, resume, cancel, retry — and **delete**, which removes the job from VyDrill |
| **Converter** | Transcode, remux or extract audio with FFmpeg |
| **Media Library** | Search, open, reveal or remove everything you have downloaded |
| **Diagnostics** | Binary health, the JavaScript runtime and solver, FFmpeg capabilities |

Several details worth knowing:

* **Search YouTube without leaving VyDrill.** Type a title, channel or topic
  in the Stream screen and choose a result to inspect it in VyDrill's own
  player. Search uses yt-dlp locally and is not a YouTube embed, so adverts,
  overlays and YouTube's player UI remain absent. Searching does not interrupt
  playback, and choosing a result does not auto-play it — the existing Play,
  Music only and quality controls still apply.
* **Deleting never throws your media away.** The delete action removes the
  job from VyDrill — the record, its outputs and its library entries — and
  the **downloaded file stays exactly where it is**. The file is yours; the
  record is VyDrill's.
* **A failed download is still cleaned up.** A transfer that never finished
  leaves a `.part` file behind so a retry can resume it. That leftover
  belongs to no finished file, so the delete action removes it.
* **Long titles work.** The file name is measured in **bytes**, not
  characters, with room reserved for the suffixes yt-dlp and FFmpeg append
  while a transfer is in flight. A 800-character title — or one written in a
  script whose characters take three bytes each — downloads like any other.
  The source's full title is kept in the record even when the *name* is
  shortened.
* **Playback can leave the Stream screen.** The Stream player stays mounted
  after it is opened, so changing tabs and coming back keeps the same video,
  position, speed and engine session instead of showing a blank page. The
  Player card holds four real checkboxes in a compact 2 × 2 grid:
  **Background playback** (enabled by default), **Picture-in-Picture**,
  **Music only** and **Auto play next**. There is no global playback badge on
  the Dashboard or any other screen.
* **Picture-in-Picture follows the desktop.** The native floating player uses
  the standard API where the desktop webview provides it and WebKit's
  presentation-mode API as a fallback. Playback is kept alive while the app
  is hidden or the screen is locked where the operating system permits it;
  an explicit OS sleep or suspend still takes precedence and cannot be
  overridden by an application.
* **Music only really means audio only.** The engine selects the source's
  audio track and never downloads, decodes or writes a video stream. A
  browser-compatible track is relayed directly; enhanced or re-encoded sound
  is carried by an audio-only FFmpeg writer.
* **The interface adapts to the window.** The navigation becomes a compact
  rail at smaller sizes, and the cards reflow from one column to two as the
  available space changes. The supported minimum is 800 × 600.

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

## Support and contact

There is a person behind VyDrill, and this is how to reach them:

| For | Write to |
| --- | --- |
| A fault, or something that does not work | **osdev.admin@gmail.com** — attach the bundle exported from the Diagnostics screen |
| A question about the licence or the terms | **osdev.admin@gmail.com** — the "Terms & Legal" screen has the same address |
| Permission to use VyDrill commercially | **osdev.admin@gmail.com** — permission is given in writing, per use |
| A suggestion, a translation or a patch | **osdev.admin@gmail.com** |

No account is needed and no telemetry is sent — a plain email is all. The
address is shown on the Terms & Legal screen and on the Diagnostics screen,
where support is actually being offered.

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

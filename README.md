# VyDrill

**From Stream to Storage**

A local-first, cross-platform desktop media acquisition and processing utility for
Windows, Linux and macOS.

VyDrill is a media *workflow manager*, not a thin download button. It inspects
permitted media sources, exposes the formats and qualities that are genuinely
available, manages persistent download / conversion jobs, processes media through
FFmpeg, and organises completed files into a searchable local library.

> **Legal boundary.** VyDrill only retrieves content where the user owns it, has
> permission, or the source explicitly authorises downloading. It does **not**
> bypass DRM, paywalls, authentication controls, access restrictions or any
> technical protection measure. See `docs/SECURITY.md`.

---

## Architecture

```
┌──────────────────────────────────────────────────────────────┐
│  React + TypeScript  (apps/desktop/frontend)                │
│  dark / light / system themes · shadcn-style primitives      │
└───────────────────────────┬──────────────────────────────────┘
                            │  typed IPC (Tauri commands)
┌───────────────────────────▼──────────────────────────────────┐
│  Tauri 2 / Rust host  (apps/desktop/src-tauri)               │
│  window · command allowlist · sidecar lifecycle              │
└───────────────────────────┬──────────────────────────────────┘
                            │  newline-delimited JSON (stdout)
┌───────────────────────────▼──────────────────────────────────┐
│  Python sidecar  (backend/vydrill_engine)                    │
│  adapters · queue · SQLite · FFmpeg · diagnostics             │
└──────────────────────────────────────────────────────────────┘
```

| Layer            | Technology                          |
| ---------------- | ----------------------------------- |
| Desktop shell    | Tauri 2 + Rust                      |
| Frontend         | React + TypeScript + Tailwind CSS   |
| Media engine     | Python 3.11+ sidecar                |
| Processing       | FFmpeg + FFprobe                    |
| Persistence      | SQLite (stdlib `sqlite3`)           |
| IPC              | Tauri commands + versioned NDJSON sidecar protocol |

See `docs/ARCHITECTURE.md` for the controlling product baseline.

---

## Repository layout

```
VyDrill/
├── apps/desktop/frontend/      # React + TS UI
├── apps/desktop/src-tauri/     # Rust desktop host
├── backend/vydrill_engine/     # Python engine / sidecar
├── tools/ffmpeg/               # FFmpeg source, per-target binaries, licences
├── build/                      # build scripts, manifests, patches
├── docs/                       # SRS, TDD, IPC contracts, security, build docs
├── tests/                      # fixtures, e2e, cross-platform
└── .github/workflows/          # native CI build matrix
```

---

## Prerequisites

### Runtime (bundled in release builds — not needed by end users)

| Component | Notes |
| --------- | ----- |
| Python 3.11+ | Bundled into the sidecar via PyInstaller |
| FFmpeg + FFprobe | Bundled per target; see `tools/ffmpeg/` |

### Development

| Component | Version | Linux install |
| --------- | ------- | ------------- |
| Rust | stable | `curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs \| sh` |
| Node.js | ≥ 20 | https://nodejs.org |
| Python | ≥ 3.11 | `sudo apt install python3-venv python3-dev` |
| Tauri system libs | — | `sudo apt install libwebkit2gtk-4.1-dev libxdo-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev build-essential curl wget file` |
| Git | any | `sudo apt install git` |

---

## Quick start (development)

```bash
# 1. Backend
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest

# 2. Frontend
cd ../apps/desktop/frontend
npm install
npm run dev

# 3. Desktop shell (requires Rust + Tauri system libs)
cd ../src-tauri
cargo tauri dev
```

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

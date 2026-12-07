# Third-Party Notices — VyDrill

**Project:** VyDrill — "From Stream to Storage"
**Version:** 1.0.0
**Applies to:** every published VyDrill release

VyDrill redistributes and depends on the third-party software listed below.
This file is regenerated for every release and must match the dependencies
actually shipped. The FFmpeg-specific notice that ships alongside the bundled
binaries is [`../tools/ffmpeg/licenses/THIRD_PARTY_NOTICES.md`](../tools/ffmpeg/licenses/THIRD_PARTY_NOTICES.md).

VyDrill is delivered in two forms. The **Python distributions** — the wheel,
the source distribution and the portable bundle — are OS-neutral and contain
no native executables: the application is pure Python plus a compiled web
interface. The **desktop installers** are built per operating system and
architecture and are self-contained; they bundle the Python runtime, every
dependency, the JavaScript runtime and FFmpeg, so that no system Python is
required on the target machine. FFmpeg and FFprobe are the only
platform-specific binaries in either form.

The exact third-party components carried by each installer are listed below
and are the same as the ones the Python distribution depends on.

---

## 1. VyDrill's own licence

| Field | Value |
|---|---|
| Component | VyDrill application code |
| Licence | Proprietary — VyDrill Educational Use Licence, see [`../LICENSE`](../LICENSE) |
| Copyright | Sandeep Lohani |
| Contact | osdev.admin@gmail.com |

VyDrill itself is **not** open source. It is provided for educational,
research, study, evaluation and personal non-commercial use only, and it
may not be decompiled, reverse engineered, modified, sold or distributed
without the Developer's prior written permission. The full terms are in
[`../LICENSE`](../LICENSE), and they are also shown in the "Terms & Legal"
screen inside the application.

Permission, questions about the licence, and reports of a fault are all
sent to **osdev.admin@gmail.com**. The address is shown in the licence
itself, on the "Terms & Legal" screen and on the Diagnostics screen.

Every third-party component listed below is licensed separately by its own
authors and under its own terms. Those licences are unaffected by VyDrill's
own licence, and nothing in it restricts the use of a component that is
licensed under its own terms.

---

## 2. FFmpeg and FFprobe

| Field | Value |
|---|---|
| Component | FFmpeg (includes FFprobe) |
| Version | 9.0.2 |
| Upstream | https://ffmpeg.org/ |
| Source | https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz |
| Source SHA-256 | `8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e` |
| Licence | **LGPL-3.0-or-later** |
| Licence texts | [`../tools/ffmpeg/licenses/FFmpeg-LICENSES/`](../tools/ffmpeg/licenses/FFmpeg-LICENSES/) |
| Build script | `build/scripts/build-ffmpeg.sh` |
| Per-target manifests | `tools/ffmpeg/binaries/<target>/build-manifest.json` |
| Corresponding source | `tools/ffmpeg/source/ffmpeg-9.0.2/` |

### 2.1 Why LGPL-3.0 and not LGPL-2.1

`--enable-version3` is enabled because `libzimg` is licensed LGPL-3.0. FFmpeg's
own `configure` reports the result:

```
License: LGPL version 3 or later
```

### 2.2 What is deliberately absent

No GPL and no nonfree components are enabled. Specifically:

| Component | Licence | Status | Consequence |
|---|---|---|---|
| `libx264` | GPL-2.0-or-later | **not enabled** | No H.264 *encoding* |
| `libx265` | GPL-2.0-or-later | **not enabled** | No H.265 *encoding* |
| `libfdk_aac` | nonfree and unredistributable | **not enabled** | AAC uses FFmpeg's native encoder |
| `libdavs2` | GPL-2.0-or-later | **not enabled** | No DAVS2 support |

FFmpeg's `configure` refuses to enable a GPL library without `--enable-gpl`:

```
libx264 is gpl and --enable-gpl is not specified.
```

The effect on VyDrill is limited to **encoding**. Downloading, merging (stream
copy), remuxing and audio extraction are unaffected, because none of them
re-encode the video stream. A user who needs H.264/H.265 encoding can point
VyDrill at their own FFmpeg build through the `user_ffmpeg_path` setting; the
engine probes that build at runtime and offers only the formats it can produce.

### 2.3 External codec libraries

The default build links these libraries. Each retains its own licence; the
inventory is regenerated into each per-target manifest under `library_licences`.

| Library | Licence | Used for |
|---|---|---|
| `libmp3lame` | LGPL-2.0 | MP3 encoding — **required** |
| `libopus` | BSD-3-Clause | Opus encoding |
| `libvorbis` | BSD-3-Clause | Ogg Vorbis encoding |
| `libvpx` | BSD-3-Clause | VP8/VP9 |
| `libwebp` | BSD-3-Clause | WebP still images |
| `libzimg` | LGPL-3.0 | High-quality image scaling |
| `libxml2` | MIT | Metadata parsing |
| `libbluray` | LGPL-2.1 | Blu-ray playlist/structure parsing |
| `libdav1d` | BSD-2-Clause | AV1 decoding |
| `libaom` | BSD-2-Clause | AV1 encoding |
| `libsvtav1` | BSD-3-Clause | AV1 encoding |
| `libtheora` | BSD-3-Clause | Theora encoding |
| `libopenjpeg` | BSD-2-Clause | JPEG 2000 |
| `libjxl` | BSD-3-Clause | JPEG XL |
| `libplacebo` | LGPL-2.1 | Video filtering |
| `vpl` (Intel oneVPL) | Apache-2.0 | Hardware acceleration |
| `freetype2` | FTL or GPL-2.0 | Font rendering |
| `fontconfig` | MIT | Font configuration |
| `libass` | ISC | Subtitle rendering |

`libmp3lame` is required because MP3 output is a core product requirement. The
remaining libraries are optional: the build script includes each one only when
the build host provides a **static** archive, and records the rest under
`skipped_libraries`.

### 2.4 Corresponding source

The complete corresponding source for the bundled binaries is kept in
`tools/ffmpeg/source/ffmpeg-9.0.2/` and can be redistributed alongside them.
The exact configure flags are recorded in each per-target manifest, and the
build instructions are in `build/scripts/build-ffmpeg.sh`.

---

## 3. yt-dlp

| Field | Value |
|---|---|
| Component | yt-dlp (media extraction library) |
| Version | 2026.10.26 |
| Upstream | https://github.com/yt-dlp/yt-dlp |
| Licence | The Unlicense (public domain) |
| Licence text | https://github.com/yt-dlp/yt-dlp/blob/master/LICENSE |

yt-dlp is installed as a library dependency and imported as a source-adapter
library, not as a separate process. It is what gives VyDrill its coverage of
every site it supports, through the universal adapter.

---

## 3.1 yt-dlp-ejs

| Field | Value |
|---|---|
| Component | yt-dlp-ejs (JavaScript challenge-solver scripts) |
| Version | 0.8.0 |
| Upstream | https://github.com/yt-dlp/yt-dlp-ejs |
| Licence | The Unlicense (public domain) — the same terms as yt-dlp |
| Licence text | https://github.com/yt-dlp/yt-dlp-ejs/blob/master/LICENSE |

Several sites answer with a JavaScript challenge page that has to be solved
before the real media formats can be listed. `yt-dlp-ejs` ships those solver
scripts as ordinary JavaScript inside the wheel, so VyDrill never has to fetch
executable code from the network at runtime.

The JavaScript **engine** that runs the scripts is not redistributed. VyDrill
uses one that is already installed on the machine (Deno, Node.js 22 or newer,
Bun or QuickJS) or one the user points it at in Settings. When no engine is
available the application still runs; only the challenge-protected sources are
affected.

---

## 4. Python runtime and packages

The wheel depends on the packages below. Each retains its own licence.

### 4.1 Runtime dependencies (redistributed with the application)

| Package | Version | Licence | Purpose |
|---|---|---|---|
| yt-dlp | 2026.10.26 | Unlicense | The extraction library behind every source adapter |
| yt-dlp-ejs | 0.8.0 | Unlicense | The JavaScript challenge-solver scripts yt-dlp needs for protected sites |
| pywebview | 6.2.1 | BSD-3-Clause | Hosts the interface in the operating system's webview |
| requests | 2.34.2 | Apache-2.0 | A transitive dependency of yt-dlp |
| urllib3 | 2.8.0 | MIT | A transitive dependency of requests |
| certifi | 2026.10.23 | MPL-2.0 | A transitive dependency of requests |
| charset-normalizer | 3.5.2 | MIT | A transitive dependency of requests |
| idna | 3.20 | BSD-3-Clause | A transitive dependency of requests |
| proxy_tools | 0.1.0 | MIT | A transitive dependency of pywebview |
| typing_extensions | 4.16.0 | PSF-2.0 | A transitive dependency of pywebview |

The optional `ffmpeg` extra adds:

| Package | Version | Licence | Purpose |
|---|---|---|---|
| static-ffmpeg | 2.7 | MIT | Provisions a matching FFmpeg/FFprobe build for the running OS |

### 4.2 Optional extra

The `vydrill[ffmpeg]` extra installs `static-ffmpeg`, which supplies a
prebuilt FFmpeg and FFprobe for the operating system the application is
running on. It is **not** required: VyDrill also finds FFmpeg on the system
`PATH` or at a user-configured path.

### 4.3 Development-only tooling (not redistributed)

`pytest`, `pytest-asyncio`, `ruff`, `mypy`, `build`, `wheel` and their
transitive dependencies.

> **Note on `certifi`.** `certifi` is MPL-2.0. MPL-2.0 is a file-level
> copyleft licence: it requires that modifications to the bundled Mozilla CA
> certificate bundle be published, but it does not affect the licensing of the
> work that merely links against it. The unmodified bundle is redistributed.

> **Note on `pywebview`.** `pywebview` is BSD-3-Clause and links against the
> operating system's own webview engine (WebView2 on Windows, WKWebView on
> macOS, WebKitGTK on Linux). Those engines are supplied by the operating
> system and are not redistributed by VyDrill.

---

## 5. Front-end packages

### Runtime dependencies

| Package | Version | Licence |
|---|---|---|
| react | 19.3.1 | MIT |
| react-dom | 19.3.1 | MIT |
| lucide-react | 1.67.0 | ISC |
| clsx | 2.1.1 | MIT |
| tailwind-merge | 3.7.0 | MIT |

### Build and test tooling (not redistributed)

| Package | Version | Licence |
|---|---|---|
| vite | 8.3.5 | MIT |
| vitest | 5.1.0 | MIT |
| typescript | 5.9.3 | Apache-2.0 |
| typescript-eslint | 8.72.1 | MIT |
| eslint | 9.39.5 | MIT |
| @eslint/js | 9.39.5 | MIT |
| eslint-plugin-react-hooks | 5.2.0 | MIT |
| eslint-plugin-react-refresh | 0.4.26 | MIT |
| globals | 15.15.0 | MIT |
| tailwindcss | 4.3.4 | MIT |
| @tailwindcss/vite | 4.3.4 | MIT |
| @vitejs/plugin-react | 6.2.1 | MIT |
| @testing-library/react | 16.3.3 | MIT |
| @testing-library/jest-dom | 7.0.1 | MIT |
| jsdom | 30.1.3 | MIT |
| @types/node | 26.6.6 | MIT |
| @types/react | 19.3.1 | MIT |
| @types/react-dom | 19.3.1 | MIT |

### Retired front-end packages

The following packages belonged to the retired Tauri host and are **no longer
dependencies**. They are recorded here for audit purposes only:

| Package | Licence | Status |
|---|---|---|
| `@tauri-apps/api` | MIT / Apache-2.0 | Removed |
| `@tauri-apps/plugin-dialog` | MIT / Apache-2.0 | Removed |
| `@tauri-apps/plugin-opener` | MIT / Apache-2.0 | Removed |

The same applies to the retired Rust crates (`tauri`, `serde`, `tokio` and the
rest of the host's dependency tree): the host has been removed from the tree
entirely. It is neither built nor shipped, and its sources are not part of
this repository.

---

## 6. Fonts and icons

| Asset | Licence | Notes |
|---|---|---|
| VyDrill wordmark and app icons | Project-owned | Derived from the supplied logo artwork |
| Lucide icons | ISC | Via `lucide-react` |
| Inter (font stack) | SIL Open Font License 1.1 | Referenced by name only; the application does not redistribute the font file |

---

## 7. Source terms and acceptable use

VyDrill retrieves media only from sources the user is authorised to use. Each
adapter is reviewed individually before it is enabled, and the review is
recorded in the decision log.

The source's own terms continue to apply to the content the user downloads,
independently of VyDrill's licence. VyDrill does not bypass DRM, paywalls or
access controls; an access-control failure is surfaced to the user as a typed
error rather than worked around. The `SOURCE_DRM_PROTECTED` error is
non-retryable by design.

---

## 8. Release checklist

Before publishing a release, confirm that:

- [ ] This file has been regenerated and matches the shipped dependencies.
- [ ] The resolved Python dependency versions match §4 (a lockfile is
      generated from the installed environment for the release).
- [ ] The resolved Node dependency versions match §5.
- [ ] Every target's `build-manifest.json` exists, records a licence, and its
      binary checksums match the staged files.
- [ ] The `library_licences` inventory in each manifest matches the libraries
      actually linked into that binary.
- [ ] The FFmpeg licence texts are present next to the binaries.
- [ ] The corresponding source (`tools/ffmpeg/source/ffmpeg-<version>/`) is
      included in, or offered alongside, the distribution.
- [ ] An SBOM has been generated for the release.
- [ ] The licence review has been repeated if FFmpeg or any codec dependency
      changed since the last release.

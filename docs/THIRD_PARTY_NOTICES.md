# Third-Party Notices — VyDrill

**Project:** VyDrill — "From Stream to Storage"
**Version:** 1.0.0
**Controlling baseline:** [`ARCHITECTURE.md`](./ARCHITECTURE.md) §11.4, §19

VyDrill redistributes and depends on the third-party software listed below.
This file is regenerated for every release and must match the binaries actually
shipped. The FFmpeg-specific notice that ships alongside the bundled binaries
is [`../tools/ffmpeg/licenses/THIRD_PARTY_NOTICES.md`](../tools/ffmpeg/licenses/THIRD_PARTY_NOTICES.md).

---

## 1. VyDrill's own licence

| Field | Value |
|---|---|
| Component | VyDrill application code |
| Licence | MIT — see [`../LICENSE`](../LICENSE) |
| Copyright | VyDrill Contributors |

The MIT licence is compatible with the LGPL-3.0-or-later FFmpeg build and with
the permissive licences of every other dependency listed here.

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

yt-dlp is bundled into the Python sidecar as a source-adapter library, not as a
separate process.

---

## 4. Python runtime and packages

The PyInstaller sidecar bundles the Python runtime and the packages below. Each
retains its own licence.

| Package | Version | Licence |
|---|---|---|
| yt-dlp | 2026.10.26 | Unlicense |
| requests | 2.34.2 | Apache-2.0 |
| urllib3 | 2.8.0 | MIT |
| certifi | 2026.10.23 | MPL-2.0 |
| charset-normalizer | 3.5.2 | MIT |
| idna | 3.20 | BSD-3-Clause |

Development-only tooling (not redistributed in the application): `pytest`,
`pytest-asyncio`, `ruff`, `mypy`, `pyinstaller` and their transitive
dependencies.

> **Note on `certifi`.** `certifi` is MPL-2.0. MPL-2.0 is a file-level
> copyleft licence: it requires that modifications to the bundled Mozilla CA
> certificate bundle be published, but it does not affect the licensing of the
> work that merely links against it. The unmodified bundle is redistributed.

---

## 5. Rust crates (desktop host)

| Crate | Licence |
|---|---|
| tauri | MIT / Apache-2.0 |
| tauri-plugin-dialog | MIT / Apache-2.0 |
| tauri-plugin-opener | MIT / Apache-2.0 |
| tauri-plugin-single-instance | MIT / Apache-2.0 |
| serde | MIT / Apache-2.0 |
| serde_json | MIT / Apache-2.0 |
| tokio | MIT |
| thiserror | MIT / Apache-2.0 |
| log | MIT / Apache-2.0 |
| env_logger | MIT / Apache-2.0 |

The exact resolved versions and the full transitive inventory are published as
a machine-readable SBOM with each release.

---

## 6. Front-end packages

### Runtime dependencies

| Package | Version | Licence |
|---|---|---|
| react | 19.3.1 | MIT |
| react-dom | 19.3.1 | MIT |
| @tauri-apps/api | 2.12.4 | MIT / Apache-2.0 |
| @tauri-apps/plugin-dialog | 2.8.4 | MIT / Apache-2.0 |
| @tauri-apps/plugin-opener | 2.7.2 | MIT / Apache-2.0 |
| lucide-react | 1.67.0 | ISC |
| clsx | 2.1.1 | MIT |
| tailwind-merge | 3.7.0 | MIT |

### Build and test tooling (not redistributed)

| Package | Version | Licence |
|---|---|---|
| vite | 8.3.5 | MIT |
| vitest | 5.1.0 | MIT |
| typescript | 5.9.3 | Apache-2.0 |
| tailwindcss | 4.3.4 | MIT |
| @tailwindcss/vite | 4.3.4 | MIT |
| @vitejs/plugin-react | 6.2.1 | MIT |
| @testing-library/react | 16.3.3 | MIT |
| @testing-library/jest-dom | 7.0.1 | MIT |
| jsdom | 30.1.3 | MIT |

---

## 7. Fonts and icons

| Asset | Licence | Notes |
|---|---|---|
| VyDrill wordmark and app icons | Project-owned | Derived from the supplied logo artwork |
| Lucide icons | ISC | Via `lucide-react` |
| Inter (font stack) | SIL Open Font License 1.1 | Referenced by name only; the application does not redistribute the font file |

---

## 8. Source terms and acceptable use

VyDrill retrieves media only from sources the user is authorised to use. Each
adapter is reviewed individually before it is enabled, and the review is
recorded in the decision log.

The source's own terms continue to apply to the content the user downloads,
independently of VyDrill's licence. VyDrill does not bypass DRM, paywalls or
access controls; an access-control failure is surfaced to the user as a typed
error rather than worked around. The `SOURCE_DRM_PROTECTED` error is
non-retryable by design.

---

## 9. Release checklist

Before publishing a release, confirm that:

- [ ] This file has been regenerated and matches the shipped binaries.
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

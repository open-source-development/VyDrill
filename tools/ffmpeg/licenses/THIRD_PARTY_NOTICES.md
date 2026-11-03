# Third-Party Notices — Bundled FFmpeg Binaries

This notice ships **with the bundled FFmpeg and FFprobe binaries** in
`tools/ffmpeg/binaries/<target>/`. The project-wide notice — covering yt-dlp,
the Python runtime, the Rust crates and the front-end packages — is at
[`../../../docs/THIRD_PARTY_NOTICES.md`](../../../docs/THIRD_PARTY_NOTICES.md).

This file is regenerated for every release. The release checklist requires that
it matches the actual binaries shipped (architecture §11.4).

---

## FFmpeg

| Field | Value |
| ----- | ----- |
| Component | FFmpeg (includes FFprobe) |
| Version | 9.0.2 (see `tools/ffmpeg/source/`) |
| Upstream | https://ffmpeg.org/ |
| Source | https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz |
| Source SHA-256 | `8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e` |
| Licence | **LGPL-3.0-or-later** |
| Licence texts | `tools/ffmpeg/licenses/FFmpeg-LICENSES/` |
| Build script | `build/scripts/build-ffmpeg.sh` |
| Manifests | `tools/ffmpeg/binaries/<target>/build-manifest.json` |

### Licence configuration

The build script enables **no** GPL-only and **no** nonfree components, so the
default build is LGPL-3.0-or-later. (`--enable-version3` is required by
`libzimg`, which is LGPL-3.0; without it the build would be LGPL-2.1-or-later.)
Enabling either a GPL or a nonfree component changes the redistribution
obligations for the combined work and must be an explicit, reviewed product and
legal decision before it happens.

`libx264` and `libx265` are **not** enabled: FFmpeg's `configure` refuses to
enable a GPL library unless `--enable-gpl` is also passed ("libx264 is gpl and
--enable-gpl is not specified"), and linking them would make the binary GPL.
The effect is limited to H.264/H.265 *encoding* — downloading, merging (stream
copy), remuxing and audio extraction are unaffected.

The exact configure flags actually used for each shipped binary, and the
inventory of external codec libraries linked into it with their individual
licences, are recorded in that binary's `build-manifest.json`.

### Source offer

The complete corresponding source for the bundled FFmpeg binaries is kept in
`tools/ffmpeg/source/` and can be redistributed alongside the binaries. Build
instructions and the exact configure flags are in
`build/scripts/build-ffmpeg.sh`.

### Licence texts included

| File | Covers |
| --- | --- |
| `COPYING.LGPLv3` | LGPL v3 — the licence of the default build |
| `COPYING.LGPLv2.1` | LGPL v2.1 — for reference |
| `COPYING.GPLv3` | GPL v3 — for reference |
| `COPYING.GPLv2` | GPL v2 — for reference |
| `LICENSE.md` | FFmpeg's own licence summary and the list of enabled libraries |


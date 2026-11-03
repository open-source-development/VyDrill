#!/usr/bin/env bash
#
# Build FFmpeg from source for a target platform.
#
# A compiled binary only runs on the OS and CPU architecture it was built for.
# This script must be run on the target operating system — FFmpeg is not
# cross-compiled by this project (architecture §10.1, §10.3).
#
# Usage:
#   build/scripts/build-ffmpeg.sh [--gpl] <target> [version]
#
# Targets:
#   linux-x86_64     Linux, 64-bit Intel/AMD
#   linux-arm64      Linux, 64-bit ARM
#   windows-x86_64   Windows, 64-bit Intel/AMD (run from MSYS2 / Git Bash)
#   macos-x86_64     macOS Intel          (run on an Intel Mac)
#   macos-arm64      macOS Apple Silicon  (run on an Apple Silicon Mac)
#
# Examples:
#   build/scripts/build-ffmpeg.sh linux-x86_64 9.0.2
#   build/scripts/build-ffmpeg.sh --gpl macos-arm64 9.0.2
#
# --gpl enables libx264/libx265 and changes the licence of the resulting
# binary from LGPL to GPL. See "LICENSING" below before using it.
#
set -euo pipefail

# --- Licensing --------------------------------------------------------------
#
# The default build is LGPL and deliberately contains no GPL or nonfree
# components. This matters in two ways:
#
#   1. FFmpeg's configure refuses to build a GPL library unless --enable-gpl
#      is passed ("libx264 is gpl and --enable-gpl is not specified"), so
#      listing --enable-libx264 without --enable-gpl aborts the build.
#   2. Linking libx264 or libx265 makes the binary GPL. That changes the
#      redistribution obligations for the whole application, so it is an
#      explicit opt-in (--gpl), never the default.
#
# VyDrill does not need to *encode* H.264/H.265: its pipeline downloads,
# merges (stream copy), remuxes and extracts audio. H.264/H.265 encoding is
# only available when the user points VyDrill at their own FFmpeg build via
# the `user_ffmpeg_path` setting, or when a GPL build is made with --gpl.
#
# LICENSING:
#   default (no --gpl)  ->  LGPL-3.0-or-later
#   --gpl               ->  GPL-3.0-or-later
#
# Obtain legal review before public distribution, per architecture §11.3.

GPL_MODE=0
if [[ "${1:-}" == "--gpl" ]]; then
  GPL_MODE=1
  shift
fi

TARGET="${1:-}"
VERSION="${2:-9.0.2}"

if [[ -z "$TARGET" ]]; then
  echo "usage: $0 [--gpl] <target> [version]" >&2
  exit 2
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SOURCE_DIR="$REPO_ROOT/tools/ffmpeg/source"
OUTPUT_DIR="$REPO_ROOT/tools/ffmpeg/binaries/$TARGET"

case "$TARGET" in
  linux-x86_64)  PLATFORM="linux";  ARCH="x86_64" ;;
  linux-arm64)   PLATFORM="linux";  ARCH="aarch64" ;;
  windows-x86_64) PLATFORM="windows"; ARCH="x86_64" ;;
  macos-x86_64) PLATFORM="macos";  ARCH="x86_64" ;;
  macos-arm64)   PLATFORM="macos";  ARCH="arm64" ;;
  *)
    echo "unknown target: $TARGET" >&2
    exit 2
    ;;
esac

if [[ "$PLATFORM" == "linux" && "$ARCH" == "aarch64" && "$(uname -m)" != "aarch64" ]]; then
  echo "warning: building linux-arm64 on $(uname -m); cross-compilation is not verified." >&2
fi

command -v pkg-config >/dev/null || {
  echo "error: pkg-config is required (install pkg-config and the -dev packages)." >&2
  exit 1
}

# --- Library probing --------------------------------------------------------
#
# Optional libraries are best-effort: a library is enabled only when the build
# host provides both its pkg-config module and a static archive. The static
# archive matters because the shipped binary must not depend on the end
# user's system having the codec libraries installed.
#
# Each entry is "pkg-config-module:configure-flag:short-licence".

REQUIRED_LIBS=(
  "libmp3lame:--enable-libmp3lame:LGPL-2.0"
)

OPTIONAL_LIBS=(
  "libopus:--enable-libopus:BSD-3-Clause"
  "libvorbis:--enable-libvorbis:BSD-3-Clause"
  "libvpx:--enable-libvpx:BSD-3-Clause"
  "libwebp:--enable-libwebp:BSD-3-Clause"
  "libzimg:--enable-libzimg:LGPL-3.0"
  "libxml2:--enable-libxml2:MIT"
  "libbluray:--enable-libbluray:LGPL-2.1"
  "libdav1d:--enable-libdav1d:BSD-2-Clause"
  "libaom:--enable-libaom:BSD-2-Clause"
  "libsvtav1:--enable-libsvtav1:BSD-3-Clause"
  "libtheora:--enable-libtheora:BSD-3-Clause"
  "libopenjpeg:--enable-libopenjpeg:BSD-2-Clause"
  "libjxl:--enable-libjxl:BSD-3-Clause"
  "libplacebo:--enable-libplacebo:LGPL-2.1"
  "vpl:--enable-libvpl:Apache-2.0"
  "freetype2:--enable-libfreetype:FTL-or-GPL-2.0"
  "fontconfig:--enable-libfontconfig:MIT"
  "libass:--enable-libass:ISC"
)

if [[ "$GPL_MODE" == "1" ]]; then
  GPL_LIBS=(
    "libx264:--enable-libx264:GPL-2.0-or-later"
    "libx265:--enable-libx265:GPL-2.0-or-later"
  )
else
  GPL_LIBS=()
fi

# Return 0 when the module exists and a static archive for it is available.
static_lib_available() {
  local module="$1"
  pkg-config --exists "$module" 2>/dev/null || return 1

  local dirs
  dirs="$(pkg-config --libs-only-L --static "$module" 2>/dev/null \
    | tr ' ' '\n' | sed -n 's/^-L//p')"
  [[ -z "$dirs" ]] && return 1

  local dir
  while IFS= read -r dir; do
    [[ -d "$dir" ]] || continue
    # libmp3lame -> libmp3lame*.a, opus -> libopus*.a, etc.
    local stem="${module#lib}"
    if compgen -G "$dir/lib${stem}*.a" >/dev/null 2>&1; then
      return 0
    fi
  done <<< "$dirs"

  return 1
}

ENABLED_LIBS=()
SKIPPED_LIBS=()

probe_libs() {
  local mode="$1"   # required | optional
  shift
  local entry module flag licence
  for entry in "$@"; do
    module="${entry%%:*}"
    local rest="${entry#*:}"
    flag="${rest%%:*}"
    licence="${rest#*:}"

    if static_lib_available "$module"; then
      ENABLED_LIBS+=("$flag")
      LIB_LICENCES+=("$module=$licence")
      echo "  + $module ($licence)"
    else
      if [[ "$mode" == "required" ]]; then
        echo "error: required library '$module' is missing or has no static archive." >&2
        echo "       Install its development package, e.g. 'lib${module#lib}-dev'." >&2
        exit 1
      fi
      SKIPPED_LIBS+=("$module")
      echo "  - $module (not available with a static archive — skipped)"
    fi
  done
}

LIB_LICENCES=()

echo "==> FFmpeg $VERSION for $TARGET"
echo "==> Probing build host for libraries"

probe_libs required "${REQUIRED_LIBS[@]}"
probe_libs optional "${OPTIONAL_LIBS[@]}"
if [[ "$GPL_MODE" == "1" ]]; then
  probe_libs required "${GPL_LIBS[@]}"
fi

# --- 1. Obtain the source --------------------------------------------------
SRC="$SOURCE_DIR/ffmpeg-$VERSION"
if [[ ! -d "$SRC" ]]; then
  echo "==> Downloading FFmpeg $VERSION source"
  WORK_DIR="$(mktemp -d)"
  trap 'rm -rf "$WORK_DIR"' EXIT
  ARCHIVE="$WORK_DIR/ffmpeg-$VERSION.tar.xz"
  curl --proto '=https' --tlsv1.2 -fL \
    "https://ffmpeg.org/releases/ffmpeg-$VERSION.tar.xz" -o "$ARCHIVE"
  echo "$ARCHIVE  ffmpeg-$VERSION.tar.xz" | sha256sum > "$SOURCE_DIR/source-checksums.txt"
  tar -xf "$ARCHIVE" -C "$SOURCE_DIR"
fi

# --- 2. Configure ----------------------------------------------------------
#
# The binary is built statically (--disable-shared) and links the external
# codec libraries statically (--pkg-config-flags=--static) so the staged
# executable runs on a machine with no FFmpeg or codec packages installed.
# The C library itself stays dynamic, which every supported OS provides.

CONFIGURE_FLAGS=(
  --prefix="$PWD/.vydrill-install"
  --disable-debug
  --disable-doc
  --disable-ffplay
  --enable-ffprobe
  --disable-shared
  --enable-static
  --enable-pic
  --disable-x86asm
  --pkg-config-flags=--static
)

if [[ "$GPL_MODE" == "1" ]]; then
  CONFIGURE_FLAGS+=(--enable-gpl --enable-version3)
  LICENCE="GPL-3.0-or-later"
  LICENCE_NOTES="GPL build: --enable-gpl with libx264 and libx265. The binary is GPL-3.0-or-later and its redistribution obligations differ from the default LGPL build. Obtain legal review before distributing."
else
  # --enable-version3 is required by libzimg (LGPL-3.0). It makes FFmpeg
  # LGPL-3.0-or-later rather than LGPL-2.1-or-later.
  CONFIGURE_FLAGS+=(--enable-version3)
  LICENCE="LGPL-3.0-or-later"
  LICENCE_NOTES="LGPL build: no GPL and no nonfree components are enabled. --enable-version3 is required by libzimg (LGPL-3.0), so the resulting binary is LGPL-3.0-or-later. H.264/H.265 encoding is not included; supply your own FFmpeg via the user_ffmpeg_path setting or build with --gpl."
fi

CONFIGURE_FLAGS+=("${ENABLED_LIBS[@]}")

echo "==> Configuring"
cd "$SRC"
make distclean >/dev/null 2>&1 || true
./configure "${CONFIGURE_FLAGS[@]}"

# --- 3. Build --------------------------------------------------------------
JOBS="$( (command -v nproc >/dev/null && nproc) || sysctl -n hw.ncpu || echo 4)"
echo "==> Building with $JOBS jobs (this takes a while)"
make -j"$JOBS"

# --- 4. Install ------------------------------------------------------------
echo "==> Installing"
make install

# --- 5. Stage the binaries and write a manifest ----------------------------
INSTALL_DIR="$SRC/.vydrill-install"
mkdir -p "$OUTPUT_DIR"
rm -f "$OUTPUT_DIR/ffmpeg" "$OUTPUT_DIR/ffmpeg.exe" \
      "$OUTPUT_DIR/ffprobe" "$OUTPUT_DIR/ffprobe.exe"

cp "$INSTALL_DIR/bin/ffmpeg" "$OUTPUT_DIR/ffmpeg"
cp "$INSTALL_DIR/bin/ffprobe" "$OUTPUT_DIR/ffprobe"
[[ "$PLATFORM" == "windows" ]] && {
  mv "$OUTPUT_DIR/ffmpeg" "$OUTPUT_DIR/ffmpeg.exe"
  mv "$OUTPUT_DIR/ffprobe" "$OUTPUT_DIR/ffprobe.exe"
}
chmod +x "$OUTPUT_DIR/ffmpeg" "$OUTPUT_DIR/ffprobe" 2>/dev/null || true

# --- 6. Verify the staged binary ------------------------------------------
# A build that cannot execute is a failed build. This also proves the static
# link did not leave a dependency on the build host's codec libraries.
echo "==> Verifying the staged binary"
if ! "$OUTPUT_DIR/ffmpeg" -version >/dev/null 2>&1; then
  echo "error: the staged ffmpeg binary does not run." >&2
  echo "       It probably has unresolved shared-library dependencies." >&2
  ldd "$OUTPUT_DIR/ffmpeg" 2>/dev/null | grep 'not found' >&2 || true
  exit 1
fi
FFMPEG_VERSION_LINE="$("$OUTPUT_DIR/ffmpeg" -version | head -1)"

FFMPEG_SHA="$(sha256sum "$OUTPUT_DIR/ffmpeg" | cut -d' ' -f1)"
FFPROBE_SHA="$(sha256sum "$OUTPUT_DIR/ffprobe" | cut -d' ' -f1)"
BUILD_DATE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
SOURCE_SHA="$(sha256sum "$SOURCE_DIR/ffmpeg-$VERSION.tar.xz" 2>/dev/null | cut -d' ' -f1 || echo null)"

json_array() {
  local first=1
  printf '['
  for item in "$@"; do
    [[ $first -eq 1 ]] || printf ', '
    printf '"%s"' "$item"
    first=0
  done
  printf ']'
}

LIB_LICENCE_JSON="$(printf '%s\n' "${LIB_LICENCES[@]:-}" | sed '/^$/d' \
  | awk -F= '{printf "%s\"%s\": \"%s\"", (NR>1 ? ", " : ""), $1, $2}')"

cat > "$OUTPUT_DIR/build-manifest.json" <<JSON
{
  "name": "ffmpeg",
  "version": "$VERSION",
  "target": "$TARGET",
  "source": {
    "kind": "source",
    "version": "$VERSION",
    "url": "https://ffmpeg.org/releases/ffmpeg-$VERSION.tar.xz",
    "sha256": ${SOURCE_SHA:-null}
  },
  "configure_flags": $(json_array "${CONFIGURE_FLAGS[@]}"),
  "licence": "$LICENCE",
  "licence_notes": "$LICENCE_NOTES",
  "library_licences": {${LIB_LICENCE_JSON}},
  "skipped_libraries": $(json_array "${SKIPPED_LIBS[@]:-}"),
  "binaries": {
    "ffmpeg": { "file": "ffmpeg$([ "$PLATFORM" = windows ] && echo .exe)", "sha256": "$FFMPEG_SHA" },
    "ffprobe": { "file": "ffprobe$([ "$PLATFORM" = windows ] && echo .exe)", "sha256": "$FFPROBE_SHA" }
  },
  "built_at": "$BUILD_DATE",
  "builder": "$(uname -srm)",
  "verified": true,
  "version_line": "$FFMPEG_VERSION_LINE",
  "status": "built"
}
JSON

echo "==> Done: $OUTPUT_DIR"
echo "    licence  $LICENCE"
echo "    ffmpeg   sha256 $FFMPEG_SHA"
echo "    ffprobe  sha256 $FFPROBE_SHA"

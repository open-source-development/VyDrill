#!/usr/bin/env bash
#
# Fetch a trusted prebuilt FFmpeg for local development.
#
# This is a DEVELOPMENT convenience only. Release builds use binaries produced
# by build/scripts/build-ffmpeg.sh on each target, with their own manifest and
# checksums (architecture §10.3, §19.1).
#
# Usage:
#   build/scripts/fetch-prebuilt-ffmpeg.sh <target>
#
# Targets: linux-x86_64 | windows-x86_64 | macos-x86_64 | macos-arm64
#
set -euo pipefail

TARGET="${1:-}"
if [[ -z "$TARGET" ]]; then
  echo "usage: $0 <target>" >&2
  exit 2
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUTPUT_DIR="$REPO_ROOT/tools/ffmpeg/binaries/$TARGET"

# These are the widely used community builds. For a release, build from source
# instead so the configure flags and licence position are yours.
declare -A URLS=(
  [linux-x86_64]="https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz"
  [windows-x86_64]="https://github.com/GyanD/codexffmpeg/releases/latest/download/ffmpeg-release-full.7z"
  [macos-x86_64]="https://evermeet.cx/ffmpeg/getrelease/zip"
  [macos-arm64]="https://www.osxexperts.net/ffmpeg80arm.zip"
)

URL="${URLS[$TARGET]:-}"
if [[ -z "$URL" ]]; then
  echo "no prebuilt source known for $TARGET — use build/scripts/build-ffmpeg.sh" >&2
  exit 2
fi

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

echo "==> Fetching a development FFmpeg for $TARGET"
curl --proto '=https' --tlsv1.2 -fL "$URL" -o "$WORK_DIR/download"

case "$TARGET" in
  *windows*) (cd "$WORK_DIR" && 7z x -y download >/dev/null 2>&1 || unzip -q download) ;;
  *macos*)   (cd "$WORK_DIR" && unzip -q download) ;;
  *)         (cd "$WORK_DIR" && tar -xf download) ;;
esac

mkdir -p "$OUTPUT_DIR"
FOUND=0
while IFS= read -r -d '' binary; do
  name="$(basename "$binary")"
  case "$name" in
    ffmpeg|ffmpeg.exe)   cp "$binary" "$OUTPUT_DIR/ffmpeg${name##*.}" ;;
    ffprobe|ffprobe.exe) cp "$binary" "$OUTPUT_DIR/ffprobe${name##*.}" ;;
  esac
  [[ "$name" == ffmpeg* || "$name" == ffprobe* ]] && FOUND=1
done < <(find "$WORK_DIR" -type f \( -name 'ffmpeg' -o -name 'ffmpeg.exe' -o -name 'ffprobe' -o -name 'ffprobe.exe' \) -print0)

if [[ "$FOUND" -eq 0 ]]; then
  echo "could not find ffmpeg/ffprobe in the downloaded archive" >&2
  exit 1
fi

chmod +x "$OUTPUT_DIR/ffmpeg" "$OUTPUT_DIR/ffprobe" 2>/dev/null || true

cat > "$OUTPUT_DIR/build-manifest.json" <<JSON
{
  "name": "ffmpeg",
  "version": "development-prebuilt",
  "target": "$TARGET",
  "source": {
    "kind": "prebuilt",
    "url": "$URL",
    "note": "Development only. Release binaries are built from source by build/scripts/build-ffmpeg.sh."
  },
  "licence": "varies-by-build — review before redistribution",
  "binaries": {
    "ffmpeg":  { "file": "ffmpeg",  "sha256": "$(sha256sum "$OUTPUT_DIR/ffmpeg"  | cut -d' ' -f1)" },
    "ffprobe": { "file": "ffprobe", "sha256": "$(sha256sum "$OUTPUT_DIR/ffprobe" | cut -d' ' -f1)" }
  },
  "built_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "status": "development-prebuilt"
}
JSON

echo "==> Done: $OUTPUT_DIR"
"$OUTPUT_DIR/ffmpeg" -version | head -n 1 || true

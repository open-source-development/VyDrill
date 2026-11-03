#!/usr/bin/env bash
#
# Build the Python engine sidecar with PyInstaller.
#
# PyInstaller is NOT a cross-compiler. The sidecar must be built on the
# operating system it will run on (architecture §10.1, §19.1).
#
# Usage:
#   build/scripts/build-sidecar.sh <target>
#
# Targets: linux-x86_64 | linux-arm64 | windows-x86_64 | macos-x86_64 | macos-arm64
#
set -euo pipefail

TARGET="${1:-}"
if [[ -z "$TARGET" ]]; then
  echo "usage: $0 <target>" >&2
  exit 2
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BACKEND="$REPO_ROOT/backend"
TAURI_BINARIES="$REPO_ROOT/apps/desktop/src-tauri/binaries"

case "$TARGET" in
  linux-x86_64)   RUST_TRIPLE="x86_64-unknown-linux-gnu" ;;
  linux-arm64)    RUST_TRIPLE="aarch64-unknown-linux-gnu" ;;
  windows-x86_64) RUST_TRIPLE="x86_64-pc-windows-msvc" ;;
  macos-x86_64)   RUST_TRIPLE="x86_64-apple-darwin" ;;
  macos-arm64)    RUST_TRIPLE="aarch64-apple-darwin" ;;
  *)
    echo "unknown target: $TARGET" >&2
    exit 2
    ;;
esac

echo "==> Building the sidecar for $TARGET ($RUST_TRIPLE)"

cd "$BACKEND"

if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --quiet --upgrade pip
pip install --quiet -e ".[dev]"

echo "==> Running PyInstaller"
rm -rf "$BACKEND/dist" "$BACKEND/build"
pyinstaller \
  --noconfirm \
  --clean \
  --onefile \
  --name vydrill-engine \
  --distpath "$BACKEND/dist" \
  --workpath "$BACKEND/build" \
  --specpath "$BACKEND" \
  --paths "$BACKEND" \
  --hidden-import yt_dlp \
  --collect-submodules yt_dlp \
  --collect-all certifi \
  "$BACKEND/vydrill_engine/__main__.py"

# Tauri expects the sidecar beside the binaries directory with the target
# triple as a suffix.
mkdir -p "$TAURI_BINARIES"
cp "$BACKEND/dist/vydrill-engine" "$TAURI_BINARIES/vydrill-engine-$RUST_TRIPLE"
[[ "$TARGET" == windows-* ]] && mv "$TAURI_BINARIES/vydrill-engine-$RUST_TRIPLE" \
  "$TAURI_BINARIES/vydrill-engine-$RUST_TRIPLE.exe"
chmod +x "$TAURI_BINARIES/vydrill-engine-$RUST_TRIPLE" 2>/dev/null || true

echo "==> Done: $TAURI_BINARIES/vydrill-engine-$RUST_TRIPLE"
echo "    sha256 $(sha256sum "$TAURI_BINARIES/vydrill-engine-$RUST_TRIPLE" | cut -d' ' -f1)"

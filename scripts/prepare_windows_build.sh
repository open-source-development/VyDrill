#!/bin/bash
# Prepare files for Windows build
# Creates a portable package with all necessary source files and build scripts

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PREP_DIR="$REPO_ROOT/build/windows_prep"
OUTPUT_DIR="$REPO_ROOT/dist/windows_build_package"

echo "==> Preparing Windows build package..."

# Clean and create output directory
rm -rf "$OUTPUT_DIR"
mkdir -p "$OUTPUT_DIR"

# Copy essential directories
echo "==> Copying source files..."
rsync -a \
  --exclude='.git' \
  --exclude='.gitignore' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='.venv' \
  --exclude='.mypy_cache' \
  --exclude='.pytest_cache' \
  --exclude='.ruff_cache' \
  --exclude='build-venv' \
  --exclude='build-venv-i386' \
  --exclude='build/installers' \
  --exclude='apps/installers' \
  --exclude='dist' \
  --exclude='*.log' \
  --exclude='*.deb' \
  --exclude='*.tar.xz' \
  --exclude='*.msi' \
  --exclude='*.egg-info' \
  --exclude='apps/Mobile_apk' \
  --exclude='tools/ffmpeg' \
  --exclude='certs/*.key' \
  --exclude='certs/*.pfx' \
  --exclude='certs/*.p12' \
  --exclude='certs/*.keystore' \
  --exclude='.env' \
  --exclude='.env.*' \
  "$REPO_ROOT/" "$OUTPUT_DIR/"

# Remove any Linux-specific build artifacts
find "$OUTPUT_DIR" -type d -name 'installer-*' -exec rm -rf {} + 2>/dev/null || true
find "$OUTPUT_DIR" -type d -name 'pyinstaller-*' -exec rm -rf {} + 2>/dev/null || true

# Create a README for Windows build
cat > "$OUTPUT_DIR/BUILD_WINDOWS_README.md" << 'EOF'
# VyDrill Windows Build Package

This package contains all source files needed to build VyDrill Windows installers.

## Quick Start

1. Open PowerShell or Command Prompt as Administrator
2. Navigate to this directory
3. Run the build script:

```cmd
python -m venv build-venv
build-venv\Scripts\activate
build-venv\Scripts\pip install pyinstaller yt-dlp yt-dlp-ejs pywebview static-ffmpeg
build-venv\Scripts\python.exe build/scripts/build_installers.py --arch both --platform windows --skip-deb --skip-tar
```

## Requirements

- Windows 10/11 (64-bit)
- Python 3.11+
- WiX Toolset v3.x or v4.x (for .msi builds)
  - Download: https://wixtoolset.org/releases/
  - Ensure `candle.exe` and `light.exe` are in PATH

## Build Options

```cmd
# Build both architectures (.msi + .tar.xz)
build-venv\Scripts\python.exe build/scripts/build_installers.py --arch both --platform windows

# Build only 64-bit .msi
build-venv\Scripts\python.exe build/scripts/build_installers.py --arch amd64 --platform windows --skip-tar

# Build only portable .tar.xz (no WiX needed)
build-venv\Scripts\python.exe build/scripts/build_installers.py --arch both --platform windows --skip-deb --skip-msi

# Use existing PyInstaller output
build-venv\Scripts\python.exe build/scripts/build_installers.py --skip-pyinstaller --arch both --platform windows --skip-deb --skip-tar
```

## 32-bit (i386) build

A 64-bit Python cannot produce a 32-bit executable.  Install the 32-bit
Python (https://www.python.org/downloads/windows/) and use it to create a
separate venv:

```cmd
C:\Python312-32\python.exe -m venv build-venv-i386
build-venv-i386\Scripts\pip install pyinstaller yt-dlp yt-dlp-ejs pywebview static-ffmpeg
build-venv-i386\Scripts\python.exe build/scripts/build_installers.py --arch i386 --platform windows --skip-deb --skip-tar
```

The build script checks the produced executable's architecture and fails with
an explicit message if it does not match the requested target.

## Output

Installers will be placed in `apps/installers/`:
- `vydrill-1.0.0-windows-amd64.msi`
- `vydrill-1.0.0-windows-i386.msi`
- `vydrill-1.0.0-windows-amd64.tar.xz`
- `vydrill-1.0.0-windows-i386.tar.xz`

## Signing

After building, sign the .msi files:

```cmd
signtool sign /a /t http://timestamp.digicert.com /n "VyDrill Team" apps\installers\vydrill-1.0.0-windows-amd64.msi
signtool sign /a /t http://timestamp.digicert.com /n "VyDrill Team" apps\installers\vydrill-1.0.0-windows-i386.msi
```

## Troubleshooting

**WiX not found:**
- Install WiX Toolset from https://wixtoolset.org/releases/
- Add `C:\Program Files (x86)\WiX Toolset v3.11\bin` (or v4.x path) to PATH
- Restart terminal

**PyInstaller fails:**
- Ensure all dependencies are installed in build-venv
- Run with `--log-level=DEBUG` for more output

**Architecture issues:**
- 32-bit builds on 64-bit Windows work with `--arch i386`
- If 32-bit fails, install 32-bit Python or build on 32-bit Windows

EOF

echo "==> Windows build package created at: $OUTPUT_DIR"
echo "==> Contents:"
ls -la "$OUTPUT_DIR"
echo ""
echo "==> To transfer to Windows: compress $OUTPUT_DIR and copy to Windows machine"
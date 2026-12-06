#!/bin/bash
# Build 32-bit (i386) Linux installers for VyDrill
# Requires sudo access to install i386 development packages

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "========================================"
echo "Building VyDrill 32-bit (i386) Linux Installers"
echo "========================================"
echo ""
echo "This script requires sudo access to install i386 development packages."
echo "It will install the following packages:"
echo "  - python3.12-venv:i386"
echo "  - python3.12-dev:i386"
echo "  - libc6-dev-i386"
echo "  - libgtk-3-dev:i386"
echo "  - libwebkit2gtk-4.1-dev:i386"
echo "  - libjavascriptcoregtk-4.1-dev:i386"
echo "  - libsoup-3.0-dev:i386"
echo ""

read -p "Continue? [y/N] " -n 1 -r
echo ""
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo "Aborted."
    exit 1
fi

# Check if running with sudo or can escalate
if [[ $EUID -ne 0 ]]; then
    if ! command -v sudo &> /dev/null; then
        echo "Error: sudo not available. Run as root or install sudo."
        exit 1
    fi
    SUDO="sudo"
else
    SUDO=""
fi

# Install i386 development packages
echo "==> Installing i386 development packages..."
$SUDO apt-get update -qq
$SUDO apt-get install -y \
    python3.12-venv:i386 \
    python3.12-dev:i386 \
    libc6-dev-i386 \
    libgtk-3-dev:i386 \
    libwebkit2gtk-4.1-dev:i386 \
    libjavascriptcoregtk-4.1-dev:i386 \
    libsoup-3.0-dev:i386

# Create 32-bit virtual environment
echo "==> Creating 32-bit Python virtual environment..."
VENV_DIR="$REPO_ROOT/build-venv-i386"
rm -rf "$VENV_DIR"
linux32 python3.12 -m venv "$VENV_DIR"

# Install dependencies in 32-bit venv
echo "==> Installing Python dependencies in 32-bit venv..."
"$VENV_DIR/bin/pip" install --upgrade pip setuptools wheel
"$VENV_DIR/bin/pip" install pyinstaller yt-dlp pywebview cryptography requests websockets mutagen secretstorage curl_cffi urllib3

# Build with 32-bit Python
echo "==> Building PyInstaller executable for i386..."
"$VENV_DIR/bin/python" "$REPO_ROOT/build/scripts/build_installers.py" --arch i386 --platform linux --skip-msi

echo ""
echo "========================================"
echo "32-bit build complete!"
echo "========================================"
echo ""
echo "Installers in: $REPO_ROOT/apps/installers/"
ls -la "$REPO_ROOT/apps/installers/"*i386* 2>/dev/null || echo "No i386 installers found"
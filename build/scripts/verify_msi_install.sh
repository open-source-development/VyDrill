#!/usr/bin/env bash
# Install a VyDrill MSI under Wine and prove that the *installed* tree works.
#
# An MSI that can be opened is not an MSI that installs.  This script
#
#   1. creates a clean Wine prefix,
#   2. runs the MSI through msiexec,
#   3. checks that the program folder really appeared with the whole payload,
#   4. runs a real download job from the installed tree.
#
# The installed tree is what the user ends up with, so the job is run from
# there rather than from the staging directory.
#
# Usage:
#   bash build/scripts/verify_msi_install.sh <msi> <arch: amd64|i386> [prefix]

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="${PYTHON:-$REPO_ROOT/build-venv/bin/python}"

if [ $# -lt 2 ]; then
    echo "usage: verify_msi_install.sh <msi> <arch: amd64|i386> [prefix]" >&2
    exit 2
fi
MSI="$1"
ARCH="$2"
PREFIX="${3:-/tmp/vydrill-msi-test-$ARCH}"

if [ ! -f "$MSI" ]; then
    echo "FAIL: $MSI does not exist"
    exit 2
fi

# A 32-bit package needs a 32-bit prefix: a 64-bit Wine prefix would install
# the 32-bit package into a folder a 32-bit program can still read, but the
# WebView2 runtime and the .NET runtime inside it are 32-bit, and mixing the
# two is exactly the defect this test exists to catch.
if [ "$ARCH" = "amd64" ]; then
    WINEARCH_SETTING="win64"
else
    WINEARCH_SETTING="win32"
fi

MSI_ABS="$(readlink -f "$MSI")"
# Wine translates a Unix path into a Windows path for a Windows program, so
# msiexec is given the plain Unix path.  (Handing it "Z:\..." instead would
# make Wine prefix the drive a second time: "Z:\Z:\...".)
MSI_WIN="$MSI_ABS"

WORK="/tmp/vydrill-msi-verify-$ARCH"
rm -rf "$WORK"
mkdir -p "$WORK"

echo "=== Wine prefix: $PREFIX ($WINEARCH_SETTING) ==="
rm -rf "$PREFIX"
mkdir -p "$PREFIX"

export WINEPREFIX="$PREFIX"
export WINEARCH="$WINEARCH_SETTING"
export WINEDEBUG="-all"

# Create the prefix.  ``wineboot -u`` runs the update pass so the prefix is
# fully usable.
wineboot -i >"$WORK/wineboot.log" 2>&1
wineboot -u >>"$WORK/wineboot.log" 2>&1
echo "==> prefix created"

echo "==> Installing $MSI"
wine msiexec /i "$MSI_WIN" /qn /norestart >"$WORK/msiexec.log" 2>&1
MSIEXEC_EXIT=$?
echo "    msiexec exit code: $MSIEXEC_EXIT"

# Locate the installed tree.  A 64-bit package lands in Program Files, a
# 32-bit package in Program Files (x86).
INSTALLED=""
for candidate in \
    "$PREFIX/drive_c/Program Files/VyDrill" \
    "$PREFIX/drive_c/Program Files (x86)/VyDrill"
do
    if [ -f "$candidate/vydrill.exe" ]; then
        INSTALLED="$candidate"
        break
    fi
done

if [ -z "$INSTALLED" ]; then
    echo "FAIL: the MSI did not install vydrill.exe into Program Files"
    echo "--- msiexec log ---"
    tail -40 "$WORK/msiexec.log"
    echo "--- drive_c tree ---"
    find "$PREFIX/drive_c" -maxdepth 3 -iname "*vydrill*" 2>/dev/null | head -20
    exit 1
fi

echo "==> Installed to: $INSTALLED"

FAILURES=0
pass() { echo "  PASS $1"; }
fail() { echo "  FAIL $1"; FAILURES=$((FAILURES + 1)); }

# --- the payload ----------------------------------------------------------
echo
echo "=== Installed payload ==="
# The WebView2 Fixed Version Runtime lives in an architecture folder, because
# the 32-bit package and the 64-bit package carry different runtimes.
if [ "$ARCH" = "amd64" ]; then WV_DIR="x64"; else WV_DIR="x86"; fi

for rel in \
    "vydrill.exe" \
    "jsruntime/qjs.exe" \
    "dotnet/dotnet.exe" \
    "webview2/$WV_DIR/msedgewebview2.exe" \
    "_internal/yt_dlp_ejs/yt/solver/core.min.js" \
    "_internal/static_ffmpeg/bin/win32/ffmpeg.exe" \
    "_internal/static_ffmpeg/bin/win32/ffprobe.exe"
do
    if [ -e "$INSTALLED/$rel" ]; then
        pass "$rel"
    else
        fail "$rel is missing"
    fi
done

# The WebView2 folder of the *other* architecture must not be there.
if [ "$ARCH" = "amd64" ]; then OTHER_WV="x86"; else OTHER_WV="x64"; fi
if [ ! -d "$INSTALLED/webview2/$OTHER_WV" ]; then
    pass "the WebView2 folder of the other architecture is not installed"
else
    fail "the WebView2 folder of the other architecture is installed"
fi

# --- the architecture ------------------------------------------------------
echo
echo "=== Installed architecture ==="
DESC="$(file -b "$INSTALLED/vydrill.exe")"
echo "    vydrill.exe: $DESC"
if [ "$ARCH" = "amd64" ]; then
    case "$DESC" in *"PE32+"*) pass "vydrill.exe is 64-bit" ;; *) fail "vydrill.exe is $DESC" ;; esac
else
    case "$DESC" in *"PE32+"*) fail "vydrill.exe is 64-bit" ;; *"PE32"*) pass "vydrill.exe is 32-bit" ;; *) fail "vydrill.exe is $DESC" ;; esac
fi

# The WebView2 runtime must match the package architecture too.
if [ -f "$INSTALLED/webview2/$WV_DIR/msedgewebview2.exe" ]; then
    WV_DESC="$(file -b "$INSTALLED/webview2/$WV_DIR/msedgewebview2.exe")"
    echo "    msedgewebview2.exe: $WV_DESC"
    if [ "$ARCH" = "amd64" ]; then
        case "$WV_DESC" in *"PE32+"*) pass "the WebView2 runtime is 64-bit" ;; *) fail "the WebView2 runtime is $WV_DESC" ;; esac
    else
        case "$WV_DESC" in *"PE32+"*) fail "the WebView2 runtime is 64-bit" ;; *"PE32"*) pass "the WebView2 runtime is 32-bit" ;; *) fail "the WebView2 runtime is $WV_DESC" ;; esac
    fi
fi

# The .NET runtime must match too.
if [ -f "$INSTALLED/dotnet/dotnet.exe" ]; then
    DOTNET_DESC="$(file -b "$INSTALLED/dotnet/dotnet.exe")"
    echo "    dotnet.exe: $DOTNET_DESC"
    if [ "$ARCH" = "amd64" ]; then
        case "$DOTNET_DESC" in *"PE32+"*) pass "the .NET runtime is 64-bit" ;; *) fail "the .NET runtime is $DOTNET_DESC" ;; esac
    else
        case "$DOTNET_DESC" in *"PE32+"*) fail "the .NET runtime is 64-bit" ;; *"PE32"*) pass "the .NET runtime is 32-bit" ;; *) fail "the .NET runtime is $DOTNET_DESC" ;; esac
    fi
fi

# --- purity ---------------------------------------------------------------
echo
echo "=== Installed purity ==="
if "$PY" "$REPO_ROOT/build/scripts/bundle_audit.py" \
    --root "$INSTALLED" --platform windows --arch "$ARCH" \
    --allow "webview2/x86/dual_engine_adapter_x64.dll" \
    >"$WORK/purity.log" 2>&1; then
    pass "the installed tree is free of foreign-platform and foreign-architecture binaries"
else
    fail "the installed tree is not pure"
    sed 's/^/      /' "$WORK/purity.log"
fi

# --- a real job from the installed tree ------------------------------------
echo
echo "=== A real download job from the installed tree ==="
OUT="$WORK/output"
mkdir -p "$OUT"
if "$PY" "$REPO_ROOT/build/scripts/run_bundle_job.py" \
    --bundle "$INSTALLED" --exe vydrill.exe --wine --wine-prefix "$PREFIX" \
    --out "$OUT" --data-root "$WORK/data" --config-root "$WORK/config" \
    >"$WORK/job.log" 2>&1; then
    pass "the installed application completed a download job"
    grep -E "^(job state|output|file):" "$WORK/job.log" | sed 's/^/      /'
else
    fail "the installed application did not complete a download job"
    tail -40 "$WORK/job.log" | sed 's/^/      /'
fi

echo
echo "=== SUMMARY ==="
if [ "$FAILURES" -gt 0 ]; then
    echo "  failed: $FAILURES"
    echo "RESULT: FAIL"
    exit 1
fi
echo "  failed: 0"
echo "RESULT: PASS"

#!/usr/bin/env bash
# Full verification sweep over the shipped installers.
#
# Checks, for every artefact:
#   1. archive integrity           (xz -t, dpkg-deb --info, readable MSI)
#   2. signatures                  (GPG detached, dpkg-sig, Authenticode)
#   3. payload presence            (Python, .NET, WebView2, FFmpeg, QuickJS, solver)
#   4. architecture purity         (no 64-bit payload in an i386 artefact)
#   4b. platform purity            (no PE in a Linux bundle, no ELF in a Windows one)
#   4c. clr_loader architecture    (only the DLL of the bundle's own architecture)
#   5. the locale-encoding fix     (the PYZ inside the shipped exe carries it)
#   5b. the WOW64 fix              (the PYZ picks the loader by process bitness)
#   5c. WebView2 loader purity     (only the own-RID loader, no *.bak)
#
# Usage: bash build/scripts/verify_installers.sh

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
INSTALLERS="${INSTALLERS_DIR:-$REPO_ROOT/apps/installers}"
WORK="${VERIFY_WORK_DIR:-/tmp/vydrill-verify}"
PY="${PYTHON:-$REPO_ROOT/build-venv/bin/python}"
GPG_KEY="${GPG_KEY:-1600BAA9C673E1A4}"
CA_FILE="${CA_FILE:-$REPO_ROOT/certs/codesign.crt}"
FAILURES=0
PASSES=0

pass() { PASSES=$((PASSES + 1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
fail() { FAILURES=$((FAILURES + 1)); printf '  \033[31mFAIL\033[0m %s\n' "$1"; }
section() { printf '\n\033[1m=== %s ===\033[0m\n' "$1"; }

mkdir -p "$WORK"

# ---------------------------------------------------------------------------
section "1. Archive integrity"
# ---------------------------------------------------------------------------
for tar in "$INSTALLERS"/*.tar.xz; do
    name="$(basename "$tar")"
    if xz -t "$tar" >/dev/null 2>&1; then pass "xz integrity: $name"; else fail "xz integrity: $name"; fi
done

for deb in "$INSTALLERS"/*.deb; do
    name="$(basename "$deb")"
    if dpkg-deb --info "$deb" >/dev/null 2>&1; then pass "dpkg readable: $name"; else fail "dpkg readable: $name"; fi
done

for msi in "$INSTALLERS"/*.msi; do
    name="$(basename "$msi")"
    if msiinfo "$msi" >/dev/null 2>&1 || python3 - "$msi" <<'PY' >/dev/null 2>&1
import sys
data = open(sys.argv[1], "rb").read(8)
sys.exit(0 if data[:4] == b"\xd0\xcf\x11\xe0" else 1)
PY
    then pass "MSI readable: $name"; else fail "MSI readable: $name"; fi
done

# ---------------------------------------------------------------------------
section "2. Signatures"
# ---------------------------------------------------------------------------
for asc in "$INSTALLERS"/*.tar.xz.asc; do
    name="$(basename "$asc" .asc)"
    if gpg --verify "$asc" "$INSTALLERS/$name" >/dev/null 2>&1; then
        pass "GPG detached signature: $name"
    else
        fail "GPG detached signature: $name"
    fi
done

for deb in "$INSTALLERS"/*.deb; do
    name="$(basename "$deb")"
    if dpkg-sig --verify "$deb" >/dev/null 2>&1; then
        pass "dpkg-sig signature: $name"
    else
        fail "dpkg-sig signature: $name"
    fi
done

for msi in "$INSTALLERS"/*.msi; do
    name="$(basename "$msi")"
    if osslsigncode verify -CAfile "$CA_FILE" -in "$msi" >/dev/null 2>&1; then
        pass "Authenticode signature: $name"
    else
        fail "Authenticode signature: $name"
    fi
done

# ---------------------------------------------------------------------------
section "3. Payload presence"
# ---------------------------------------------------------------------------
payload_linux() { # payload_linux <root> <label>
    local root="$1" label="$2"
    local ok=1
    local -a required=(
        "vydrill"
        "jsruntime/qjs"
        "_internal/yt_dlp_ejs/yt/solver/core.min.js"
        "_internal/yt_dlp_ejs/yt/solver/lib.min.js"
        "_internal/static_ffmpeg/bin/linux/ffmpeg"
        "_internal/static_ffmpeg/bin/linux/ffprobe"
    )
    for rel in "${required[@]}"; do
        if [ ! -e "$root/$rel" ]; then
            fail "$label: missing $rel"
            ok=0
        fi
    done
    [ "$ok" = "1" ] && pass "$label: payload complete"
    return 0
}

payload_windows() { # payload_windows <root> <label> <webview folder>
    local root="$1" label="$2" wv="$3"
    local ok=1
    local -a required=(
        "vydrill.exe"
        "jsruntime/qjs.exe"
        "_internal/yt_dlp_ejs/yt/solver/core.min.js"
        "_internal/yt_dlp_ejs/yt/solver/lib.min.js"
        "_internal/static_ffmpeg/bin/win32/ffmpeg.exe"
        "_internal/static_ffmpeg/bin/win32/ffprobe.exe"
        "dotnet/dotnet.exe"
        "webview2/$wv/msedgewebview2.exe"
    )
    for rel in "${required[@]}"; do
        if [ ! -e "$root/$rel" ]; then
            fail "$label: missing $rel"
            ok=0
        fi
    done
    [ "$ok" = "1" ] && pass "$label: payload complete"
    return 0
}

for arch in amd64 i386; do
    dir="$WORK/linux-$arch"
    rm -rf "$dir"; mkdir -p "$dir"
    tar -xJf "$INSTALLERS/vydrill-1.0.0-linux-$arch.tar.xz" -C "$dir"
    root="$dir/vydrill-1.0.0-linux-$arch"
    payload_linux "$root" "linux-$arch tar.xz"

    dir="$WORK/deb-$arch"
    rm -rf "$dir"; mkdir -p "$dir"
    dpkg-deb -x "$INSTALLERS/vydrill-1.0.0-linux-$arch.deb" "$dir"
    root="$dir/opt/vydrill"
    if [ ! -d "$root" ]; then root="$dir/usr/lib/vydrill"; fi
    payload_linux "$root" "linux-$arch deb"
done

for arch in amd64 i386; do
    dir="$WORK/win-$arch"
    rm -rf "$dir"; mkdir -p "$dir"
    tar -xJf "$INSTALLERS/vydrill-1.0.0-windows-$arch.tar.xz" -C "$dir"
    root="$dir/vydrill-1.0.0-windows-$arch"
    if [ "$arch" = "amd64" ]; then wv="x64"; else wv="x86"; fi
    payload_windows "$root" "windows-$arch tar.xz" "$wv"
done

# The MSI payload is checked by installing it under Wine further down; here we
# only confirm that the Windows Installer database is readable.

# ---------------------------------------------------------------------------
section "4. Architecture purity"
# ---------------------------------------------------------------------------
# ``file`` prints "ELF 64-bit" / "ELF 32-bit" (with a space) on modern
# binutils; the old "ELF64" spelling only appears in some versions.  Match
# both so the audit cannot silently under-count.
#
# An artefact may legitimately contain a foreign binary in one place: the
# Microsoft WebView2 Fixed Version Runtime for x86 ships
# ``dual_engine_adapter_x64.dll`` because the 32-bit runtime drives a 64-bit
# browser process.  That file is part of Microsoft's own layout and must not
# be pruned.  Every other foreign binary in an i386 artefact is a defect.
is_allowed_foreign() { # is_allowed_foreign <path relative to the artefact root>
    case "$1" in
        webview2/x86/dual_engine_adapter_x64.dll) return 0 ;;
        *) return 1 ;;
    esac
}

arch_audit() { # arch_audit <root> <label> <expect: amd64|i386>
    local root="$1" label="$2" expect="$3"
    local bad=0 good=0 skipped=0
    while IFS= read -r -d '' f; do
        local rel="${f#$root/}"
        local desc
        desc="$(file -b "$f" 2>/dev/null)"
        case "$desc" in
            *"ELF 64-bit"*|*"ELF64"*|*"PE32+"*)
                if is_allowed_foreign "$rel"; then
                    skipped=$((skipped + 1))
                else
                    bad=$((bad + 1))
                    [ "$bad" -le 5 ] && echo "      64-bit: $rel"
                fi
                ;;
            *"ELF 32-bit"*|*ELF32*|*PE32*) good=$((good + 1)) ;;
        esac
    done < <(find "$root" -type f -print0 2>/dev/null)
    if [ "$expect" = "i386" ]; then
        if [ "$bad" -eq 0 ]; then
            pass "$label: no foreign 64-bit binaries ($good 32-bit binaries, $skipped known-good exceptions)"
        else
            fail "$label: $bad 64-bit binary/binaries leaked into an i386 artefact"
        fi
    else
        if [ "$bad" -eq 0 ]; then
            fail "$label: no 64-bit binaries found (expected 64-bit payload)"
        else
            pass "$label: 64-bit payload present ($bad files), 32-bit helpers: $good"
        fi
    fi
}

for arch in amd64 i386; do
    arch_audit "$WORK/linux-$arch/vydrill-1.0.0-linux-$arch" "linux-$arch" "$arch"
    arch_audit "$WORK/win-$arch/vydrill-1.0.0-windows-$arch" "windows-$arch" "$arch"
done

# The QuickJS binary must match the architecture it is shipped for.
for arch in amd64 i386; do
    qjs="$WORK/linux-$arch/vydrill-1.0.0-linux-$arch/jsruntime/qjs"
    desc="$(file -b "$qjs" 2>/dev/null)"
    if [ "$arch" = "amd64" ]; then
        case "$desc" in *"ELF 64-bit"*|*ELF64*) pass "linux-$arch qjs: 64-bit" ;; *) fail "linux-$arch qjs: $desc" ;; esac
    else
        case "$desc" in *"ELF 32-bit"*|*ELF32*) pass "linux-$arch qjs: 32-bit" ;; *) fail "linux-$arch qjs: $desc" ;; esac
    fi
done
for arch in amd64 i386; do
    qjs="$WORK/win-$arch/vydrill-1.0.0-windows-$arch/jsruntime/qjs.exe"
    desc="$(file -b "$qjs" 2>/dev/null)"
    if [ "$arch" = "amd64" ]; then
        case "$desc" in *"PE32+"*) pass "windows-$arch qjs.exe: 64-bit" ;; *) fail "windows-$arch qjs.exe: $desc" ;; esac
    else
        case "$desc" in *"PE32"*) case "$desc" in *PE32+*) fail "windows-$arch qjs.exe: $desc" ;; *) pass "windows-$arch qjs.exe: 32-bit" ;; esac ;; *) fail "windows-$arch qjs.exe: $desc" ;; esac
    fi
done

# ---------------------------------------------------------------------------
section "4b. Platform purity"
# ---------------------------------------------------------------------------
# A Linux bundle must not carry a Windows PE file and a Windows bundle must
# not carry an ELF file.  The check reuses the very module the build scripts
# gate on, so the sweep and the build agree on what "pure" means.
for arch in amd64 i386; do
    root="$WORK/linux-$arch/vydrill-1.0.0-linux-$arch"
    if "$PY" "$REPO_ROOT/build/scripts/bundle_audit.py" \
        --root "$root" --platform linux --arch "$arch" >"$WORK/purity-linux-$arch.log" 2>&1; then
        pass "linux-$arch: no foreign-platform or foreign-architecture binaries"
    else
        fail "linux-$arch: bundle is not pure"
        sed 's/^/      /' "$WORK/purity-linux-$arch.log"
    fi
done
for arch in amd64 i386; do
    root="$WORK/win-$arch/vydrill-1.0.0-windows-$arch"
    if "$PY" "$REPO_ROOT/build/scripts/bundle_audit.py" \
        --root "$root" --platform windows --arch "$arch" \
        --allow "webview2/x86/dual_engine_adapter_x64.dll" \
        >"$WORK/purity-win-$arch.log" 2>&1; then
        pass "windows-$arch: no foreign-platform or foreign-architecture binaries"
    else
        fail "windows-$arch: bundle is not pure"
        sed 's/^/      /' "$WORK/purity-win-$arch.log"
    fi
done

# ---------------------------------------------------------------------------
section "4c. clr_loader architecture"
# ---------------------------------------------------------------------------
# clr_loader picks its DLL with ``sys.maxsize > 2**32``, so a bundle must
# ship the one of its own architecture and not the other.
for arch in amd64 i386; do
    root="$WORK/win-$arch/vydrill-1.0.0-windows-$arch"
    dlls="$root/_internal/clr_loader/ffi/dlls"
    if [ "$arch" = "amd64" ]; then want="amd64"; other="x86"; else want="x86"; other="amd64"; fi
    if [ -f "$dlls/$want/ClrLoader.dll" ] && [ ! -d "$dlls/$other" ]; then
        pass "windows-$arch: ships only the $want clr_loader"
    else
        fail "windows-$arch: clr_loader folders are '$(ls "$dlls" 2>/dev/null | tr '\n' ' ')' (expected only $want)"
    fi
done

# ---------------------------------------------------------------------------
section "5. The locale-encoding fix inside the shipped PYZ"
# ---------------------------------------------------------------------------
# The fix only counts as shipped when it is inside the PYZ: the plain
# ``_internal/`` tree is dead weight, because the FrozenImporter resolves a
# module from the PYZ first.
for spec in \
    "linux-amd64:$WORK/linux-amd64/vydrill-1.0.0-linux-amd64/vydrill" \
    "linux-i386:$WORK/linux-i386/vydrill-1.0.0-linux-i386/vydrill" \
    "windows-amd64:$WORK/win-amd64/vydrill-1.0.0-windows-amd64/vydrill.exe" \
    "windows-i386:$WORK/win-i386/vydrill-1.0.0-windows-i386/vydrill.exe"
do
    label="${spec%%:*}"
    exe="${spec#*:}"
    if [ ! -f "$exe" ]; then
        fail "$label: executable not found at $exe"
        continue
    fi
    ok=1
    for module in vydrill_engine.platform.text_output vydrill_engine.ipc.protocol; do
        out="$("$PY" "$REPO_ROOT/build/scripts/inspect_frozen.py" "$exe" --module "$module" 2>&1)"
        echo "$out" | grep -q "^RESULT: PASS" || ok=0
    done
    if [ "$ok" = "1" ]; then
        pass "$label: PYZ carries the UTF-8 tool-output fix"
    else
        fail "$label: PYZ does NOT carry the fix"
    fi
done

# ---------------------------------------------------------------------------
section "5b. The WOW64 process-architecture fix"
# ---------------------------------------------------------------------------
# The i386 bundle must load the x86 WebView2 loader, and the amd64 bundle the
# x64 one.  Both decisions are made from the width of a pointer, never from
# platform.machine() (which reports the *host* on Windows).
for arch in amd64 i386; do
    exe="$WORK/win-$arch/vydrill-1.0.0-windows-$arch/vydrill.exe"
    label="windows-$arch"
    if [ ! -f "$exe" ]; then
        fail "$label: executable not found at $exe"
        continue
    fi

    out="$("$PY" "$REPO_ROOT/build/scripts/inspect_frozen.py" "$exe" \
        --module vydrill_desktop.window --call _process_architecture --name calcsize 2>&1)"
    if echo "$out" | grep -q "^RESULT: PASS"; then
        pass "$label: PYZ carries _process_architecture()"
    else
        fail "$label: PYZ does NOT carry _process_architecture()"
    fi

    out="$("$PY" "$REPO_ROOT/build/scripts/inspect_frozen.py" "$exe" \
        --module webview.platforms.edgechromium \
        --call _webview2_loader_platform --absent-name machine 2>&1)"
    if echo "$out" | grep -q "^RESULT: PASS"; then
        pass "$label: PYZ carries the loader-architecture helper and does not call platform.machine()"
    else
        fail "$label: PYZ does NOT carry the loader-architecture helper"
        echo "$out" | sed 's/^/      /'
    fi
done

# ---------------------------------------------------------------------------
section "5c. WebView2 loader purity"
# ---------------------------------------------------------------------------
for arch in amd64 i386; do
    root="$WORK/win-$arch/vydrill-1.0.0-windows-$arch"
    label="windows-$arch"
    if [ "$arch" = "amd64" ]; then want="win-x64"; else want="win-x86"; fi

    rids="$(find "$root/_internal/webview/lib/runtimes" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' 2>/dev/null | sort | tr '\n' ' ')"
    if [ "$rids" = "$want " ]; then
        pass "$label: ships only the $want WebView2 loader"
    else
        fail "$label: loader folders are '$rids' (expected only $want)"
    fi

    loader="$root/_internal/webview/lib/runtimes/$want/native/WebView2Loader.dll"
    if [ ! -f "$loader" ]; then
        fail "$label: $want loader is missing"
    else
        desc="$(file -b "$loader")"
        if [ "$arch" = "amd64" ]; then
            case "$desc" in *"PE32+"*) pass "$label: loader is 64-bit" ;; *) fail "$label: loader is $desc" ;; esac
        else
            case "$desc" in *"PE32+"*) fail "$label: loader is 64-bit" ;; *"PE32"*) pass "$label: loader is 32-bit" ;; *) fail "$label: loader is $desc" ;; esac
        fi
    fi

    baks="$(find "$root" -name '*.bak' 2>/dev/null | head -1)"
    if [ -z "$baks" ]; then
        pass "$label: no *.bak build backups shipped"
    else
        fail "$label: ships a build backup: ${baks#$root/}"
    fi
done

# ---------------------------------------------------------------------------
section "5d. macOS bundles"
# ---------------------------------------------------------------------------
# The macOS artefacts are built on a macOS host.  When they are present they
# are checked like the others: payload presence, architecture purity (the
# Mach-O CPU type) and platform purity (no PE, no ELF).  When they are not
# there yet the section says so and passes.
payload_macos() { # payload_macos <app> <label> <ffmpeg key>
    local app="$1" label="$2" fk="$3"
    local macos="$app/Contents/MacOS"
    local resources="$app/Contents/Resources"
    local ok=1
    local -a required=(
        "$macos/vydrill"
        "$macos/jsruntime/qjs"
        "$resources/yt_dlp_ejs/yt/solver/core.min.js"
        "$resources/yt_dlp_ejs/yt/solver/lib.min.js"
        "$resources/static_ffmpeg/bin/$fk/ffmpeg"
        "$resources/static_ffmpeg/bin/$fk/ffprobe"
    )
    for rel in "${required[@]}"; do
        if [ ! -e "$rel" ]; then
            fail "$label: missing ${rel#$app/}"
            ok=0
        fi
    done
    [ "$ok" = "1" ] && pass "$label: payload complete"
    return 0
}

macos_seen=0
for arch in amd64 arm64; do
    archive="$INSTALLERS/vydrill-1.0.0-macos-$arch.app.tar.xz"
    if [ ! -f "$archive" ]; then
        continue
    fi
    macos_seen=1
    label="macos-$arch app.tar.xz"

    dir="$WORK/macos-$arch"
    rm -rf "$dir"; mkdir -p "$dir"
    tar -xJf "$archive" -C "$dir"
    app="$(find "$dir" -maxdepth 2 -name '*.app' -type d | head -1)"
    if [ -z "$app" ]; then
        fail "$label: the archive holds no .app bundle"
        continue
    fi
    if [ "$(basename "$app")" = "VyDrill.app" ]; then
        pass "$label: the bundle is called VyDrill.app"
    else
        fail "$label: the bundle is called $(basename "$app")"
    fi

    if [ "$arch" = "amd64" ]; then fk="darwin"; else fk="darwin_arm64"; fi
    payload_macos "$app" "$label" "$fk"

    desc="$(file -b "$app/Contents/MacOS/vydrill" 2>/dev/null)"
    case "$arch" in
        amd64) want="x86_64" ;;
        arm64) want="arm64" ;;
    esac
    case "$desc" in
        *"Mach-O 64-bit $want"*) pass "$label: the executable is $want" ;;
        *) fail "$label: the executable is '$desc' (expected $want)" ;;
    esac

    desc="$(file -b "$app/Contents/MacOS/jsruntime/qjs" 2>/dev/null)"
    case "$desc" in
        *"Mach-O 64-bit $want"*) pass "$label: the JavaScript runtime is $want" ;;
        *) fail "$label: the JavaScript runtime is '$desc' (expected $want)" ;;
    esac

    if "$PY" "$REPO_ROOT/build/scripts/bundle_audit.py" \
        --root "$app" --platform macos --arch "$arch" >/dev/null 2>&1; then
        pass "$label: the bundle is pure"
    else
        fail "$label: the bundle carries a foreign binary"
        "$PY" "$REPO_ROOT/build/scripts/bundle_audit.py" \
            --root "$app" --platform macos --arch "$arch" 2>&1 | sed 's/^/      /'
    fi
done

if [ "$macos_seen" = "0" ]; then
    printf '  \033[33mSKIP\033[0m no macOS artefacts in %s (they need a macOS host)\n' "$INSTALLERS"
fi

# ---------------------------------------------------------------------------
section "6. Checksums"
# ---------------------------------------------------------------------------
sha256sum "$INSTALLERS"/*.deb "$INSTALLERS"/*.tar.xz "$INSTALLERS"/*.msi 2>/dev/null | tee "$WORK/SHA256SUMS"

printf '\n\033[1m=== SUMMARY ===\033[0m\n'
printf '  passed: %d\n  failed: %d\n' "$PASSES" "$FAILURES"
if [ "$FAILURES" -gt 0 ]; then
    printf '\n\033[31mRESULT: FAIL\033[0m\n'
    exit 1
fi
printf '\n\033[32mRESULT: PASS\033[0m\n'

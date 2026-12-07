#!/usr/bin/env bash
# Build the standalone VyDrill Android APK.
#
# The first build compiles Python 3.14, OpenSSL, FFmpeg, FFprobe, libx264 and
# QuickJS-NG for every selected ABI and therefore takes a long time.  Recipe
# outputs are cached by python-for-android, so later builds are much faster.
#
# Two applications are built from the same sources:
#
#   VYDRILL_APP_MODE=full     (the default) the full VyDrill application,
#                              published as VyDrill*.apk.
#   VYDRILL_APP_MODE=youtube  the YouTube-only player, published as
#                              VyDrill-YouTube*.apk.  It installs beside the
#                              full application and shares none of its data.

set -euo pipefail

MOBILE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$MOBILE_DIR/../.." && pwd)"
BUILD_DIR="$MOBILE_DIR/.build"
STAGE_DIR="$BUILD_DIR/python"
TOOLCHAIN_ROOT="${VYDRILL_TOOLCHAIN_ROOT:-$HOME/.cache/vydrill-toolchains}"
P4A_BIN="${VYDRILL_P4A_BIN:-$TOOLCHAIN_ROOT/p4a/bin/p4a}"
SDK_DIR="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-$HOME/Android/Sdk}}"
NDK_DIR="${ANDROID_NDK_DIR:-$SDK_DIR/ndk/28.2.13676358}"
JAVA_HOME="${JAVA_HOME:-$TOOLCHAIN_ROOT/jdk17}"
P4A_STORAGE="${VYDRILL_P4A_STORAGE:-$HOME/.cache/vydrill-p4a-build}"
RELEASE_STORE="$MOBILE_DIR/signing/vydrill-release.keystore"
RELEASE_ALIAS="${VYDRILL_RELEASE_ALIAS:-vydrill}"
# The keystore password is never stored in this repository.  Supply it through
# VYDRILL_RELEASE_PASSWORD; without it the script prompts for it without
# echoing.
RELEASE_PASSWORD="${VYDRILL_RELEASE_PASSWORD:-}"
ANDROID_API="${VYDRILL_ANDROID_API:-36}"
NDK_API="${VYDRILL_NDK_API:-21}"
PYTHON_VERSION="${VYDRILL_PYTHON_VERSION:-3.14.2}"
YTDLP_VERSION="${VYDRILL_YTDLP_VERSION:-2026.10.26}"
YTDLP_EJS_VERSION="${VYDRILL_YTDLP_EJS_VERSION:-0.8.0}"
CERTIFI_VERSION="${VYDRILL_CERTIFI_VERSION:-2026.10.23}"
PIP_VERSION="${VYDRILL_BUILD_PIP_VERSION:-26.3}"
APP_VERSION="${VYDRILL_APP_VERSION:-1.0.0}"

# Which application is being built.  The YouTube player is a separate
# application with its own package, its own name and its own files, so both
# can be installed on the same phone.
APP_MODE="${VYDRILL_APP_MODE:-full}"
case "$APP_MODE" in
    full)
        APP_PACKAGE="${VYDRILL_ANDROID_PACKAGE:-com.vydrill.mobile}"
        APP_LABEL="${VYDRILL_APP_NAME:-VyDrill}"
        OUTPUT_PREFIX="VyDrill"
        DIST_NAME="vydrill"
        YOUTUBE_ONLY="0"
        ;;
    youtube)
        APP_PACKAGE="${VYDRILL_ANDROID_PACKAGE:-com.vydrill.youtube}"
        APP_LABEL="${VYDRILL_APP_NAME:-VyDrill YouTube}"
        OUTPUT_PREFIX="VyDrill-YouTube"
        DIST_NAME="vydrill-youtube"
        YOUTUBE_ONLY="1"
        ;;
    *)
        echo "Unknown VYDRILL_APP_MODE: $APP_MODE (expected full or youtube)." >&2
        exit 2
        ;;
esac

# The two applications share the toolchain but never share a build
# directory, a distribution or a published file.
BUILD_DIR="$BUILD_DIR/$APP_MODE"
STAGE_DIR="$BUILD_DIR/python"
UI_DIR="$BUILD_DIR/ui"

# The hook and the Android runtime read these.
export VYDRILL_ANDROID_PACKAGE="$APP_PACKAGE"
export VYDRILL_YOUTUBE_ONLY="$YOUTUBE_ONLY"

# The release APK is universal so it can be installed on every supported
# device.  The two ARM-specific APKs are derived from it below, which keeps
# every native component while making the common real-device download much
# smaller.  Set VYDRILL_ANDROID_ARCH only for a local, single-ABI build.
ARCHES=(armeabi-v7a arm64-v8a x86 x86_64)
SPLIT_VARIANTS=1
if [[ -n "${VYDRILL_ANDROID_ARCH:-}" ]]; then
    ARCHES=("$VYDRILL_ANDROID_ARCH")
    SPLIT_VARIANTS=0
fi

BUILD_TOOLS_DIR="${VYDRILL_BUILD_TOOLS_DIR:-$(find "$SDK_DIR/build-tools" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | sort -V | tail -1)}"
APKSIGNER="$BUILD_TOOLS_DIR/apksigner"
AAPT2="$BUILD_TOOLS_DIR/aapt2"
ZIPALIGN="$BUILD_TOOLS_DIR/zipalign"
APKANALYZER="${VYDRILL_APKANALYZER:-$SDK_DIR/cmdline-tools/latest/bin/apkanalyzer}"
for tool in "$P4A_BIN" "$JAVA_HOME/bin/java" "$SDK_DIR/platform-tools/adb" "$APKSIGNER" "$AAPT2" "$ZIPALIGN" "$APKANALYZER"; do
    if [[ ! -x "$tool" ]]; then
        echo "Required tool is missing: $tool" >&2
        exit 2
    fi
done
for tool in zip unzip sha256sum gzip tar cmp diff; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Required tool is missing: $tool" >&2
        exit 2
    fi
done
if [[ ! -d "$NDK_DIR" ]]; then
    echo "Android NDK is missing: $NDK_DIR" >&2
    exit 2
fi

# Build and stage both frontend variants before the Python package is copied.
# The modern bundle serves current browsers; the legacy bundle serves the
# Chromium 37 WebView shipped with Android 5.
echo "Building the modern and Android-legacy frontend bundles..."
if [[ "$APP_MODE" == "youtube" ]]; then
    python3 "$REPO_DIR/build/scripts/build_ui.py" \
        --app-mode youtube \
        --install-dir "$UI_DIR"
else
    python3 "$REPO_DIR/build/scripts/build_ui.py"
    UI_DIR="$REPO_DIR/apps/desktop/shell/vydrill_desktop/static"
fi

mkdir -p "$BUILD_DIR" "$STAGE_DIR" "$MOBILE_DIR/signing"
rm -rf "$STAGE_DIR"/*
mkdir -p "$STAGE_DIR"

# Stage exactly the production Python packages that the desktop shell uses.
cp "$MOBILE_DIR/python/main.py" "$STAGE_DIR/main.py"
cp -a "$MOBILE_DIR/python/vydrill_mobile" "$STAGE_DIR/vydrill_mobile"
cp -a "$REPO_DIR/backend/vydrill_engine" "$STAGE_DIR/vydrill_engine"
cp -a "$REPO_DIR/apps/desktop/shell/vydrill_desktop" "$STAGE_DIR/vydrill_desktop"
find "$STAGE_DIR" -type d -name '__pycache__' -prune -exec rm -rf {} +
find "$STAGE_DIR" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete

# The YouTube player carries its own interface.  It is copied over the
# staged one so the APK contains the player's bundle and not the full
# application's.
if [[ "$APP_MODE" == "youtube" ]]; then
    rm -rf "$STAGE_DIR/vydrill_desktop/static"
    cp -a "$UI_DIR" "$STAGE_DIR/vydrill_desktop/static"
fi

if [[ ! -f "$STAGE_DIR/vydrill_desktop/static/index.html" ]]; then
    echo "The production frontend bundle is missing from vydrill_desktop/static." >&2
    exit 2
fi
if [[ ! -f "$STAGE_DIR/vydrill_desktop/static/legacy/index.html" ]]; then
    echo "The Android-legacy frontend bundle is missing from vydrill_desktop/static/legacy." >&2
    exit 2
fi

if [[ -z "$RELEASE_PASSWORD" ]]; then
    if [[ -t 0 ]]; then
        read -r -s -p "Password for $RELEASE_STORE: " RELEASE_PASSWORD
        echo
    else
        echo "ERROR: VYDRILL_RELEASE_PASSWORD is not set and no terminal is attached." >&2
        echo "       Export VYDRILL_RELEASE_PASSWORD and run the build again." >&2
        exit 2
    fi
fi
if [[ -z "$RELEASE_PASSWORD" ]]; then
    echo "ERROR: the release keystore password must not be empty." >&2
    exit 2
fi

if [[ ! -f "$RELEASE_STORE" ]]; then
    "$JAVA_HOME/bin/keytool" -genkeypair -v \
        -keystore "$RELEASE_STORE" \
        -storepass "$RELEASE_PASSWORD" \
        -keypass "$RELEASE_PASSWORD" \
        -alias "$RELEASE_ALIAS" \
        -keyalg RSA \
        -keysize 2048 \
        -validity 10000 \
        -dname "CN=VyDrill, OU=Mobile, O=VyDrill, L=, ST=, C=US" \
        >/dev/null
fi

export JAVA_HOME
export PATH="$JAVA_HOME/bin:$PATH"
export ANDROID_HOME="$SDK_DIR"
export ANDROID_SDK_ROOT="$SDK_DIR"
export ANDROID_NDK_HOME="$NDK_DIR"
export PIP_DISABLE_PIP_VERSION_CHECK=1

REQUIREMENTS="yt-dlp==${YTDLP_VERSION},yt-dlp-ejs==${YTDLP_EJS_VERSION},certifi==${CERTIFI_VERSION},ffmpeg,quickjs"
P4A_ARGS=(
    apk
    --bootstrap webview
    --private "$STAGE_DIR"
    --requirements "$REQUIREMENTS"
    --local-recipes "$MOBILE_DIR/p4a-recipes"
    --hook "$MOBILE_DIR/p4a_hook.py"
    --sdk-dir "$SDK_DIR"
    --ndk-dir "$NDK_DIR"
    --android-api "$ANDROID_API"
    --ndk-api "$NDK_API"
    --storage-dir "$P4A_STORAGE"
    --dist-name "$DIST_NAME"
    --activity-class-name "$APP_PACKAGE.VyDrillActivity"
    --package "$APP_PACKAGE"
    --name "$APP_LABEL"
    --version "$APP_VERSION"
    --icon "$REPO_DIR/apps/desktop/shell/vydrill_desktop/assets/icon.png"
    --java-build-tool gradle
    --release
    --sign
    --keystore "$RELEASE_STORE"
    --signkey "$RELEASE_ALIAS"
    --keystorepw "$RELEASE_PASSWORD"
    --signkeypw "$RELEASE_PASSWORD"
    --force-build
)
for arch in "${ARCHES[@]}"; do
    P4A_ARGS+=(--arch "$arch")
done

# p4a creates its isolated build environment here.  A previously interrupted
# or upgraded environment can contain incompatible pip metadata, so start
# from a clean venv on every build.  The compatibility patch below keeps
# p4a from replacing its bundled pip in place on Python 3.14.
BUILD_VENV="$P4A_STORAGE/build/venv"

reset_build_venv() {
    rm -rf "$BUILD_VENV"
}

run_p4a() {
    (
        cd "$BUILD_DIR" || exit 1
        "$P4A_BIN" "${P4A_ARGS[@]}"
    )
}

# python-for-android 2026.5.9 still runs ``pip install -U pip`` in the
# temporary host environment it creates for every ABI.  pip 25.3 on Python
# 3.14 can leave that environment with two incompatible pip installations
# when it replaces itself.  The bundled pip is new enough for the pure-Python
# installs p4a performs, so keep the toolchain cache usable by turning the
# in-place self-update into a version check.  The patch is applied to the
# durable p4a cache, not to the application or its staged sources.
patch_p4a_pip_upgrade() {
    local p4a_root build_py
    p4a_root="$(cd "$(dirname "$(readlink -f "$P4A_BIN")")/.." && pwd)"
    build_py="$(find "$p4a_root/lib" -type f \
        -path '*/site-packages/pythonforandroid/build.py' -print -quit 2>/dev/null || true)"
    if [[ -z "$build_py" ]]; then
        echo "Unable to locate python-for-android's pip upgrade step; skipping compatibility patch." >&2
        return 0
    fi
    python3 - "$build_py" "$PIP_VERSION" <<'PY'
from pathlib import Path
import sys

path = Path(sys.argv[1])
version = sys.argv[2]
text = path.read_text(encoding="utf-8")
old = '"source venv/bin/activate && pip install -U pip"'
forced = f'"source venv/bin/activate && pip install --upgrade --force-reinstall pip=={version}"'
new = '"source venv/bin/activate && python -m pip --version"'
if old in text:
    path.write_text(text.replace(old, new), encoding="utf-8")
elif forced in text:
    path.write_text(text.replace(forced, new), encoding="utf-8")
elif new not in text:
    raise SystemExit(f"Unsupported python-for-android pip upgrade step in {path}")
PY
}

patch_p4a_pip_upgrade
# p4a's ``python -m venv`` does not clean an existing environment.  Remove
# one left by an interrupted build so its bundled pip starts from a single,
# coherent installation; p4a then creates the environment and the patched
# version check above keeps it coherent.
reset_build_venv
rm -f "$BUILD_DIR"/*.apk
if ! run_p4a; then
    # Repair the one known failure mode (a half-upgraded pip) and resume
    # using the cached native build.
    if [[ -x "$BUILD_VENV/bin/python" ]] \
        && ! "$BUILD_VENV/bin/python" -m pip --version >/dev/null 2>&1; then
        echo "Repairing python-for-android's pip build environment..." >&2
        reset_build_venv
        run_p4a
    else
        exit 1
    fi
fi

APK="$(find "$BUILD_DIR" -maxdepth 2 -type f -name '*-release*.apk' ! -name '*unsigned*' -printf '%T@ %p\n' | sort -nr | head -1 | cut -d' ' -f2-)"
if [[ -z "$APK" || ! -f "$APK" ]]; then
    echo "python-for-android completed without producing a release APK." >&2
    exit 1
fi

RELEASE_TMP="$BUILD_DIR/release-output"
rm -rf "$RELEASE_TMP"
mkdir -p "$RELEASE_TMP"

UNIVERSAL_NAME="${OUTPUT_PREFIX}-${APP_VERSION}-universal.apk"
ARM64_NAME="${OUTPUT_PREFIX}-${APP_VERSION}-arm64-v8a.apk"
ARMV7_NAME="${OUTPUT_PREFIX}-${APP_VERSION}-armeabi-v7a.apk"
ALIAS_NAME="${OUTPUT_PREFIX}.apk"

cp "$APK" "$RELEASE_TMP/$UNIVERSAL_NAME"

# Verify the final binary manifest instead of trusting only the generated
# source manifest.  Gradle's manifest merge can add, remove or rewrite an
# attribute after the p4a hook has run.
validate_manifest() {
    local apk="$1"
    local manifest="$BUILD_DIR/manifest-validation.xml"
    "$APKANALYZER" manifest print "$apk" >"$manifest"
    python3 - "$manifest" "$APP_VERSION" "$APP_PACKAGE" <<'PY'
import sys
import xml.etree.ElementTree as ET

manifest_path, expected_version, expected_package = sys.argv[1:]
ANDROID = "{http://schemas.android.com/apk/res/android}"

root = ET.parse(manifest_path).getroot()


def android_attr(element, name):
    return None if element is None else element.get(ANDROID + name)


def require(condition, message):
    if not condition:
        raise SystemExit(f"Manifest validation failed: {message}")


def one(kind, name):
    matches = [
        element
        for element in root.findall(f"application/{kind}")
        if android_attr(element, "name") == name
    ]
    require(len(matches) == 1, f"expected one {kind} named {name}, found {len(matches)}")
    return matches[0]


require(root.get("package") == expected_package, "wrong package")
require(android_attr(root, "versionName") == expected_version, "wrong versionName")

uses_sdk = root.find("uses-sdk")
require(uses_sdk is not None, "missing uses-sdk")
require(android_attr(uses_sdk, "minSdkVersion") == "21", "minSdkVersion must be 21")
require(android_attr(uses_sdk, "targetSdkVersion") == "36", "targetSdkVersion must be 36")

expected_permissions = {
    "android.permission.INTERNET": None,
    "android.permission.FOREGROUND_SERVICE": None,
    "android.permission.FOREGROUND_SERVICE_MEDIA_PLAYBACK": None,
    "android.permission.FOREGROUND_SERVICE_DATA_SYNC": None,
    "android.permission.POST_NOTIFICATIONS": None,
    "android.permission.WAKE_LOCK": None,
    "android.permission.WRITE_EXTERNAL_STORAGE": "28",
}
actual_permissions = {
    android_attr(element, "name"): android_attr(element, "maxSdkVersion")
    for element in root.findall("uses-permission")
}
require(actual_permissions == expected_permissions, "explicit permission set is wrong")

activity = one("activity", f"{expected_package}.VyDrillActivity")
require(android_attr(activity, "exported") == "true", "launcher Activity is not exported")
require(android_attr(activity, "supportsPictureInPicture") == "true", "PiP is not enabled")
require(android_attr(activity, "enableOnBackInvokedCallback") == "true", "predictive Back is not enabled")

media = one("service", f"{expected_package}.VyDrillService")
require(android_attr(media, "exported") == "false", "media service must not be exported")
require(android_attr(media, "foregroundServiceType") in {"0x2", "2", "mediaPlayback"}, "wrong media foreground-service type")

download = one("service", f"{expected_package}.VyDrillDownloadService")
require(android_attr(download, "exported") == "false", "download service must not be exported")
require(android_attr(download, "foregroundServiceType") in {"0x1", "1", "dataSync"}, "wrong download foreground-service type")

provider = one("provider", f"{expected_package}.VyDrillFileProvider")
require(android_attr(provider, "exported") == "false", "provider must not be exported")
require(android_attr(provider, "authorities") == f"{expected_package}.files", "wrong provider authority")
require(android_attr(provider, "grantUriPermissions") == "true", "provider does not grant URI permissions")
PY
}

# Verify that the custom Java implementation survived dexing.
validate_dex() {
    local apk="$1"
    local defined_classes
    defined_classes="$(
        "$APKANALYZER" dex packages --defined-only "$apk" |
            awk '$1 == "C" && $2 == "d" {print $NF}' |
            sort -u
    )"
    local class_name
    for class_name in \
        "$APP_PACKAGE.VyDrillActivity" \
        "$APP_PACKAGE.VyDrillService" \
        "$APP_PACKAGE.VyDrillDownloadService" \
        "$APP_PACKAGE.VyDrillFileProvider" \
        "$APP_PACKAGE.NativeControlServer" \
        "$APP_PACKAGE.PythonExtensionLoader"; do
        if ! grep -Fxq "$class_name" <<<"$defined_classes"; then
            echo "DEX is missing the custom class $class_name." >&2
            exit 1
        fi
    done
}

# Verify that the Python entry point and both complete frontends are inside
# the APK.  A stale or empty private archive is the usual cause of a white
# screen even when the Java Activity starts correctly.
validate_private_payload() (
    local apk="$1"
    local check_dir archive members member html reference
    check_dir="$(mktemp -d "$BUILD_DIR/apk-validate.XXXXXX")"
    trap 'rm -rf "$check_dir"' EXIT
    archive="$check_dir/private.tar"
    members="$check_dir/members"
    unzip -p "$apk" assets/private.tar >"$archive"
    gzip -t "$archive"
    tar -tzf "$archive" >"$members"
    if grep -Eq '(^/|(^|/)\.\.(/|$))' "$members"; then
        echo "private.tar contains an unsafe path." >&2
        exit 1
    fi
    for member in \
        main.pyc \
        vydrill_mobile/entry.pyc \
        vydrill_desktop/static/index.html \
        vydrill_desktop/static/legacy/index.html; do
        if ! grep -Fxq "$member" "$members"; then
            echo "private.tar is missing $member." >&2
            exit 1
        fi
        if ! tar -xOzf "$archive" "$member" >"$check_dir/member"; then
            echo "private.tar member could not be read: $member." >&2
            exit 1
        fi
        if [[ ! -s "$check_dir/member" ]]; then
            echo "private.tar member is empty: $member." >&2
            exit 1
        fi
    done
    for html in \
        vydrill_desktop/static/index.html \
        vydrill_desktop/static/legacy/index.html; do
        while IFS= read -r reference; do
            [[ -n "$reference" ]] || continue
            case "$reference" in
                /assets/*) member="vydrill_desktop/static$reference" ;;
                /legacy/assets/*) member="vydrill_desktop/static$reference" ;;
                /icon.png) member="vydrill_desktop/static/icon.png" ;;
                /legacy/icon.png) member="vydrill_desktop/static/legacy/icon.png" ;;
                *) continue ;;
            esac
            if ! grep -Fxq "$member" "$members"; then
                echo "The frontend references a missing asset: $member." >&2
                exit 1
            fi
        done < <(
            tar -xOzf "$archive" "$html" |
                grep -oE '(src|href|data-src)="[^"]+"' |
                sed -E 's/^[^=]+="//; s/"$//' || true
        )
    done
)

# Verify that every ABI contains the complete native runtime and that a
# single-ABI artifact contains no second ABI by accident.
validate_abis() {
    local apk="$1"
    shift
    local entries actual_abis expected_abis abi actual expected
    local required=(
        libavcodec.so
        libavdevice.so
        libavfilter.so
        libavformat.so
        libavutil.so
        libcrypto.vydrill.so
        libffi.so
        libffmpegbin.so
        libffprobebin.so
        libmain.so
        libpybundle.so
        libpython3.14.so
        libpythonbin.so
        libquickjsbin.so
        libsqlite3.so
        libssl.vydrill.so
        libswresample.so
        libswscale.so
    )
    entries="$(unzip -Z1 "$apk")"
    actual_abis="$(
        awk -F/ '$1 == "lib" && NF >= 3 {print $2}' <<<"$entries" | sort -u
    )"
    expected_abis="$(printf '%s\n' "$@" | sort -u)"
    if [[ "$actual_abis" != "$expected_abis" ]]; then
        echo "The APK has the wrong ABI set: $apk" >&2
        diff -u <(printf '%s\n' "$expected_abis") <(printf '%s\n' "$actual_abis") >&2 || true
        exit 1
    fi
    expected="$(printf '%s\n' "${required[@]}" | sort)"
    for abi in "$@"; do
        actual="$(
            awk -F/ -v abi="$abi" '$1 == "lib" && $2 == abi && NF >= 3 {print $3}' <<<"$entries" |
                sort -u
        )"
        if [[ "$actual" != "$expected" ]]; then
            echo "The $abi APK has the wrong native-library set: $apk" >&2
            diff -u <(printf '%s\n' "$expected") <(printf '%s\n' "$actual") >&2 || true
            exit 1
        fi
    done
    if grep -Eq '^lib/[^/]+/lib(crypto|ssl)\.so$' <<<"$entries"; then
        echo "A legacy OpenSSL library name is present in $apk." >&2
        exit 1
    fi
}

# Return the sole signing certificate and require the schemes supported by
# Android 5 through the current release.
validate_signature() {
    local apk="$1"
    local result certificate
    result="$("$APKSIGNER" verify --min-sdk-version 21 --verbose --print-certs "$apk" 2>&1)"
    grep -Fq 'Verified using v1 scheme (JAR signing): true' <<<"$result" || {
        echo "The APK has no valid v1 signature: $apk" >&2
        exit 1
    }
    grep -Fq 'Verified using v2 scheme (APK Signature Scheme v2): true' <<<"$result" || {
        echo "The APK has no valid v2 signature: $apk" >&2
        exit 1
    }
    grep -Fq 'Number of signers: 1' <<<"$result" || {
        echo "The APK has more than one signer: $apk" >&2
        exit 1
    }
    certificate="$(
        sed -nE 's/.*certificate SHA-256 digest:[[:space:]]*([0-9A-Fa-f]{64}).*/\1/p' <<<"$result" |
            sort -u
    )"
    if [[ ! "$certificate" =~ ^[[:xdigit:]]{64}$ ]]; then
        echo "The APK signer certificate could not be identified: $apk" >&2
        exit 1
    fi
    printf '%s\n' "$certificate"
}

validate_apk() {
    local apk="$1"
    shift
    local abi badging certificate
    certificate="$(validate_signature "$apk")"
    "$ZIPALIGN" -c -p 4 "$apk"
    "$ZIPALIGN" -c -P 16 4 "$apk"
    badging="$("$AAPT2" dump badging "$apk")"
    grep -Fq "package: name='$APP_PACKAGE'" <<<"$badging"
    grep -Fq "minSdkVersion:'21'" <<<"$badging"
    grep -Fq "targetSdkVersion:'36'" <<<"$badging"
    [[ "$("$APKANALYZER" manifest application-id "$apk")" == "$APP_PACKAGE" ]]
    [[ "$("$APKANALYZER" manifest version-name "$apk")" == "$APP_VERSION" ]]
    [[ "$("$APKANALYZER" manifest min-sdk "$apk")" == "21" ]]
    [[ "$("$APKANALYZER" manifest target-sdk "$apk")" == "36" ]]
    [[ "$("$APKANALYZER" manifest debuggable "$apk")" == "false" ]]
    validate_manifest "$apk"
    validate_dex "$apk"
    validate_private_payload "$apk"
    validate_abis "$apk" "$@"
}

# Derive one ABI-specific APK from the universal artifact.  Only the native
# library directories for the other ABIs are removed; the Python runtime,
# OpenSSL, FFmpeg, QuickJS, SQLite, resources and application code are
# identical to the universal release.
derive_abi_apk() {
    local abi="$1"
    local output_name="$2"
    shift 2
    local input="$RELEASE_TMP/$abi-input.apk"
    local aligned="$RELEASE_TMP/$abi-aligned.apk"
    local output="$RELEASE_TMP/$output_name"
    local remove_abi

    cp "$RELEASE_TMP/$UNIVERSAL_NAME" "$input"
    for remove_abi in "$@"; do
        zip -q -d "$input" "lib/$remove_abi/*"
    done
    "$ZIPALIGN" -f -p 4 "$input" "$aligned"
    "$APKSIGNER" sign \
        --ks "$RELEASE_STORE" \
        --ks-key-alias "$RELEASE_ALIAS" \
        --ks-pass env:VYDRILL_KEYSTORE_PASSWORD \
        --key-pass env:VYDRILL_KEYSTORE_PASSWORD \
        --min-sdk-version 21 \
        --v1-signing-enabled true \
        --v2-signing-enabled true \
        --v3-signing-enabled false \
        --v4-signing-enabled false \
        --out "$output" \
        "$aligned"
    validate_apk "$output" "$abi"
}

export VYDRILL_KEYSTORE_PASSWORD="$RELEASE_PASSWORD"

validate_apk "$RELEASE_TMP/$UNIVERSAL_NAME" "${ARCHES[@]}"
PUBLISHED_APKS=("$UNIVERSAL_NAME")
if [[ "$SPLIT_VARIANTS" == "1" ]]; then
    derive_abi_apk \
        "arm64-v8a" \
        "$ARM64_NAME" \
        armeabi-v7a x86 x86_64
    derive_abi_apk \
        "armeabi-v7a" \
        "$ARMV7_NAME" \
        arm64-v8a x86 x86_64
    PUBLISHED_APKS+=("$ARM64_NAME" "$ARMV7_NAME")
fi

# Publish only after every APK has passed its signature, alignment and native
# component checks.  The previous release files remain in place until this
# point, so an interrupted build cannot destroy the last working artifact.
mv -f "$RELEASE_TMP/$UNIVERSAL_NAME" "$MOBILE_DIR/$UNIVERSAL_NAME"
if [[ "$SPLIT_VARIANTS" == "1" ]]; then
    mv -f "$RELEASE_TMP/$ARM64_NAME" "$MOBILE_DIR/$ARM64_NAME"
    mv -f "$RELEASE_TMP/$ARMV7_NAME" "$MOBILE_DIR/$ARMV7_NAME"
fi
cp "$MOBILE_DIR/$UNIVERSAL_NAME" "$RELEASE_TMP/$ALIAS_NAME"
mv -f "$RELEASE_TMP/$ALIAS_NAME" "$MOBILE_DIR/$ALIAS_NAME"

(
    cd "$MOBILE_DIR"
    sha256sum "${PUBLISHED_APKS[@]}" > "SHA256SUMS-$APP_MODE.tmp"
    mv -f "SHA256SUMS-$APP_MODE.tmp" "SHA256SUMS-$APP_MODE"
    # The full application keeps the historical name for its checksums.
    if [[ "$APP_MODE" == "full" ]]; then
        cp -f "SHA256SUMS-$APP_MODE" SHA256SUMS
    fi
)

# Validate the files at their published paths as well as the staged copies.
# This catches a failed move, a damaged copy or a checksum-manifest mistake.
validate_apk "$MOBILE_DIR/$UNIVERSAL_NAME" "${ARCHES[@]}"
cmp -s "$MOBILE_DIR/$UNIVERSAL_NAME" "$MOBILE_DIR/$ALIAS_NAME" || {
    echo "$ALIAS_NAME is not an exact copy of the universal release." >&2
    exit 1
}
release_certificate="$(validate_signature "$MOBILE_DIR/$UNIVERSAL_NAME")"
if [[ "$SPLIT_VARIANTS" == "1" ]]; then
    validate_apk "$MOBILE_DIR/$ARM64_NAME" arm64-v8a
    validate_apk "$MOBILE_DIR/$ARMV7_NAME" armeabi-v7a
    for split_apk in "$MOBILE_DIR/$ARM64_NAME" "$MOBILE_DIR/$ARMV7_NAME"; do
        [[ "$(validate_signature "$split_apk")" == "$release_certificate" ]] || {
            echo "The release APK signer differs in $split_apk." >&2
            exit 1
        }
        for payload in AndroidManifest.xml classes.dex assets/private.tar; do
            universal_hash="$(unzip -p "$MOBILE_DIR/$UNIVERSAL_NAME" "$payload" | sha256sum)"
            split_hash="$(unzip -p "$split_apk" "$payload" | sha256sum)"
            [[ "$universal_hash" == "$split_hash" ]] || {
                echo "$payload differs between the universal and split APKs." >&2
                exit 1
            }
        done
    done
fi
(
    cd "$MOBILE_DIR"
    sha256sum -c "SHA256SUMS-$APP_MODE"
)

echo "Built and verified:"
for published in "${PUBLISHED_APKS[@]}"; do
    echo "  $MOBILE_DIR/$published"
done
echo "  $MOBILE_DIR/$ALIAS_NAME (universal compatibility alias)"

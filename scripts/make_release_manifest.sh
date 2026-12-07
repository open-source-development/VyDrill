#!/bin/bash
# Build the release checksum manifest for a VyDrill release.
#
# The manifest covers every artefact that is attached to the GitHub Release:
# the Linux and Windows installers, the detached GPG signatures and the
# Android APKs.  The manifest itself is then signed with the release GPG key
# so that a download can be verified end to end:
#
#   1. sha256sum -c SHA256SUMS          -- the bytes are what they claim
#   2. gpg --verify SHA256SUMS.asc      -- the manifest is ours
#
# Usage:
#   ./scripts/make_release_manifest.sh --gpg-key <key-id> [--output <dir>]
#
# Nothing is uploaded here.  The manifest is written next to the artefacts so
# it can be inspected before it is attached to the release.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
INSTALLERS_DIR="${INSTALLERS_DIR:-$REPO_ROOT/apps/installers}"
MOBILE_DIR="${MOBILE_DIR:-$REPO_ROOT/apps/Mobile_apk}"
OUTPUT_DIR="${OUTPUT_DIR:-$INSTALLERS_DIR}"
GPG_KEY=""
OUTPUT_BASENAME="SHA256SUMS"

usage() {
    sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'
    exit "${1:-0}"
}

while [ $# -gt 0 ]; do
    case "$1" in
        --gpg-key) GPG_KEY="$2"; shift 2 ;;
        --output)  OUTPUT_DIR="$2"; shift 2 ;;
        -h|--help) usage 0 ;;
        *) echo "Unknown option: $1" >&2; usage 1 ;;
    esac
done

if [ -z "$GPG_KEY" ]; then
    echo "ERROR: --gpg-key <key-id> is required" >&2
    exit 1
fi

if [ ! -d "$INSTALLERS_DIR" ]; then
    echo "ERROR: installers directory not found: $INSTALLERS_DIR" >&2
    exit 1
fi

mkdir -p "$OUTPUT_DIR"

# Collect the artefacts.  A release must not ship a half-empty manifest, so
# a missing artefact is a hard error rather than a silently shorter list.
required_installers=(
    "vydrill-1.0.0-linux-amd64.deb"
    "vydrill-1.0.0-linux-amd64.tar.xz"
    "vydrill-1.0.0-linux-amd64.tar.xz.asc"
    "vydrill-1.0.0-linux-i386.deb"
    "vydrill-1.0.0-linux-i386.tar.xz"
    "vydrill-1.0.0-linux-i386.tar.xz.asc"
    "vydrill-1.0.0-windows-amd64.msi"
    "vydrill-1.0.0-windows-amd64.tar.xz"
    "vydrill-1.0.0-windows-amd64.tar.xz.asc"
    "vydrill-1.0.0-windows-i386.msi"
    "vydrill-1.0.0-windows-i386.tar.xz"
    "vydrill-1.0.0-windows-i386.tar.xz.asc"
)
required_apks=(
    "VyDrill-1.0.0-universal.apk"
    "VyDrill-1.0.0-arm64-v8a.apk"
    "VyDrill-1.0.0-armeabi-v7a.apk"
    "VyDrill.apk"
    "VyDrill-YouTube-1.0.0-universal.apk"
    "VyDrill-YouTube-1.0.0-arm64-v8a.apk"
    "VyDrill-YouTube-1.0.0-armeabi-v7a.apk"
    "VyDrill-YouTube.apk"
)

missing=0
for name in "${required_installers[@]}"; do
    [ -f "$INSTALLERS_DIR/$name" ] || { echo "ERROR: missing installer: $name" >&2; missing=1; }
done
for name in "${required_apks[@]}"; do
    [ -f "$MOBILE_DIR/$name" ] || { echo "ERROR: missing APK: $name" >&2; missing=1; }
done
if [ "$missing" -ne 0 ]; then
    echo "" >&2
    echo "ERROR: $missing release artefact(s) are missing; refusing to publish a partial manifest." >&2
    exit 1
fi

MANIFEST="$OUTPUT_DIR/$OUTPUT_BASENAME"
TMP_MANIFEST="$MANIFEST.tmp"

{
    echo "# VyDrill 1.0.0 release manifest"
    echo "# Generated $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "# Verify with: sha256sum -c $OUTPUT_BASENAME"
    echo "#"
    for name in "${required_installers[@]}"; do
        sha256sum "$INSTALLERS_DIR/$name" | sed "s|  .*/|  |"
    done
    for name in "${required_apks[@]}"; do
        sha256sum "$MOBILE_DIR/$name" | sed "s|  .*/|  |"
    done
} >"$TMP_MANIFEST"

mv -f "$TMP_MANIFEST" "$MANIFEST"

echo "==> Manifest written: $MANIFEST"
awk '!/^#/ {print "    " $2}' "$MANIFEST"

echo "==> Verifying the manifest against the artefacts"
(
    cd "$OUTPUT_DIR"
    # The APKs live in a different directory; check them where they are.
    grep -vE '  .*\.apk$' "$MANIFEST" | grep -v '^#' >"$MANIFEST.check.tmp"
    sha256sum -c "$MANIFEST.check.tmp" >/dev/null
    rm -f "$MANIFEST.check.tmp"
)
for name in "${required_apks[@]}"; do
    (
        cd "$MOBILE_DIR"
        expected="$(awk -v f="$name" '$2 == f {print $1}' "$MANIFEST")"
        actual="$(sha256sum "$name" | cut -d' ' -f1)"
        [ "$expected" = "$actual" ] || {
            echo "ERROR: checksum mismatch for $name" >&2
            exit 1
        }
    )
done

echo "==> Signing the manifest with GPG key $GPG_KEY"
rm -f "$MANIFEST.asc"
gpg --batch --yes --detach-sign --armor --local-user "$GPG_KEY" "$MANIFEST"

echo ""
echo "Release manifest complete:"
echo "  $MANIFEST"
echo "  $MANIFEST.asc"

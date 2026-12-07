#!/bin/bash
# Sign every VyDrill installer.
#
#   * .deb      -> dpkg-sig / debsign  (GPG signature stored in DEBIAN/_gpgorigin)
#   * .tar.xz   -> GPG detached signature (<archive>.asc)
#   * .msi      -> Authenticode (osslsigncode on Linux, signtool on Windows)
#
# Usage:
#   ./sign_installers.sh --gpg-key <key-id> [--cert <pfx>] [--cert-pass <password>]
#                          [--ca-file <crt>]
#
# The certificate password is never stored in this repository.  Supply it
# through the VYDRILL_CERT_PASS environment variable, or with --cert-pass
# (which is visible in the process list and should only be used on a trusted
# machine).  Without either, the script prompts for it without echoing.
#
# Examples:
#   VYDRILL_CERT_PASS='...' ./sign_installers.sh --gpg-key 1600BAA9C673E1A4 \
#       --cert certs/codesign.pfx --ca-file certs/codesign.crt
#
#   ./sign_installers.sh --gpg-key 1600BAA9C673E1A4   # Linux artefacts only
#
# Notes:
#   * dpkg-sig is not packaged by current Ubuntu/Debian releases; install it
#     from http://archive.ubuntu.com/ubuntu/pool/universe/d/dpkg-sig/ or run
#     this script inside a container that provides it.
#   * osslsigncode is only required for the Windows .msi artefacts.
#   * Signing an already signed .msi re-signs it with the supplied
#     certificate; use --skip-existing-msi to leave signed packages alone.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
INSTALLERS_DIR="${INSTALLERS_DIR:-$REPO_ROOT/apps/installers}"
CERTS_DIR="${CERTS_DIR:-$REPO_ROOT/certs}"

GPG_KEY=""
CERT=""
CERT_PASS="${VYDRILL_CERT_PASS:-}"
CA_FILE=""
SIGN_ROLE="${SIGN_ROLE:-builder}"
TIMESTAMP_URL="${TIMESTAMP_URL:-http://timestamp.digicert.com}"
SKIP_EXISTING_MSI=0

usage() {
    sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'
    exit "${1:-0}"
}

while [ $# -gt 0 ]; do
    case "$1" in
        --gpg-key)          GPG_KEY="$2"; shift 2 ;;
        --cert)             CERT="$2"; shift 2 ;;
        --cert-pass)        CERT_PASS="$2"; shift 2 ;;
        --ca-file)          CA_FILE="$2"; shift 2 ;;
        --sign-role)        SIGN_ROLE="$2"; shift 2 ;;
        --timestamp)        TIMESTAMP_URL="$2"; shift 2 ;;
        --skip-existing-msi) SKIP_EXISTING_MSI=1; shift ;;
        -h|--help)          usage 0 ;;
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

echo "==> Signing installers in $INSTALLERS_DIR"
echo "    GPG key : $GPG_KEY"

# --------------------------------------------------------------------------
# Pre-flight integrity check -- never sign a damaged artefact
# --------------------------------------------------------------------------
# An interrupted build leaves a truncated .xz that still has a plausible file
# size.  Signing such a file produces a valid signature over a broken
# archive, which is worse than an unsigned one because users are told the
# download is trustworthy.  Check first, then sign.
check_archive_integrity() {
    local tar="$1"
    if ! xz -t "$tar" >/dev/null 2>&1; then
        echo "ERROR: $(basename "$tar") fails the xz integrity check -- refusing to sign" >&2
        return 1
    fi
    return 0
}

integrity_failures=0
for tar in "$INSTALLERS_DIR"/*.tar.xz; do
    [ -f "$tar" ] || continue
    if check_archive_integrity "$tar"; then
        echo "==> Integrity OK: $(basename "$tar")"
    else
        integrity_failures=$((integrity_failures + 1))
    fi
done

for deb in "$INSTALLERS_DIR"/*.deb; do
    [ -f "$deb" ] || continue
    if ! dpkg-deb --info "$deb" >/dev/null 2>&1; then
        echo "ERROR: $(basename "$deb") is not a readable Debian package -- refusing to sign" >&2
        integrity_failures=$((integrity_failures + 1))
    else
        echo "==> Integrity OK: $(basename "$deb")"
    fi
done

if [ "$integrity_failures" -gt 0 ]; then
    echo "" >&2
    echo "ERROR: $integrity_failures artefact(s) failed the integrity check; nothing was signed." >&2
    echo "       Rebuild the damaged artefacts and try again." >&2
    exit 1
fi

echo ""

# --------------------------------------------------------------------------
# .deb packages -- dpkg-sig embeds the signature as DEBIAN/_gpgorigin
# --------------------------------------------------------------------------
# dpkg-sig *appends* a new "_gpg<role>" member to the ar archive every time it
# signs, so re-signing an already-signed package leaves a pile of stale
# signatures behind (verified but needlessly confusing, and they bloat the
# package).  Strip any existing signature members first so that repeated runs
# of this script are idempotent and always leave exactly one signature.
strip_deb_signatures() {
    local deb="$1" member
    local -a stale=()
    while IFS= read -r member; do
        case "$member" in
            _gpg*) stale+=("$member") ;;
        esac
    done < <(ar t "$deb" 2>/dev/null || true)
    if [ "${#stale[@]}" -gt 0 ]; then
        ar d "$deb" "${stale[@]}"
        echo "    removed ${#stale[@]} stale signature member(s): ${stale[*]}"
    fi
}

if command -v dpkg-sig >/dev/null 2>&1; then
    for deb in "$INSTALLERS_DIR"/*.deb; do
        [ -f "$deb" ] || continue
        echo "==> Signing $(basename "$deb") (dpkg-sig, role=$SIGN_ROLE)"
        strip_deb_signatures "$deb"
        dpkg-sig --sign "$SIGN_ROLE" -k "$GPG_KEY" "$deb"
    done
elif command -v debsign >/dev/null 2>&1; then
    for deb in "$INSTALLERS_DIR"/*.deb; do
        [ -f "$deb" ] || continue
        echo "==> Signing $(basename "$deb") (debsign)"
        debsign -k "$GPG_KEY" "$deb"
    done
else
    echo "WARNING: neither dpkg-sig nor debsign is installed -- .deb files left unsigned" >&2
fi

# --------------------------------------------------------------------------
# .tar.xz archives -- detached GPG signature next to the archive
# --------------------------------------------------------------------------
for tar in "$INSTALLERS_DIR"/*.tar.xz; do
    [ -f "$tar" ] || continue
    echo "==> Signing $(basename "$tar") (GPG detached signature)"
    rm -f "$tar.asc"
    gpg --batch --yes --detach-sign --armor --local-user "$GPG_KEY" "$tar"
done

# --------------------------------------------------------------------------
# .msi packages -- Authenticode signature
# --------------------------------------------------------------------------
if [ -n "$CERT" ]; then
    if [ ! -f "$CERT" ]; then
        echo "ERROR: certificate not found: $CERT" >&2
        exit 1
    fi
    if [ -z "$CERT_PASS" ]; then
        read -r -s -p "Password for $CERT: " CERT_PASS
        echo
        export VYDRILL_CERT_PASS="$CERT_PASS"
    fi
    CERT="$(cd "$(dirname "$CERT")" && pwd)/$(basename "$CERT")"
    if [ -n "$CA_FILE" ]; then
        CA_FILE="$(cd "$(dirname "$CA_FILE")" && pwd)/$(basename "$CA_FILE")"
    fi
    verify_args=(verify)
    [ -n "$CA_FILE" ] && verify_args+=(-CAfile "$CA_FILE")
    for msi in "$INSTALLERS_DIR"/*.msi; do
        [ -f "$msi" ] || continue
        if [ "$SKIP_EXISTING_MSI" = "1" ] && \
           osslsigncode "${verify_args[@]}" -in "$msi" >/dev/null 2>&1; then
            echo "==> Skipping $(basename "$msi") (already signed)"
            continue
        fi
        echo "==> Signing $(basename "$msi") (Authenticode / osslsigncode)"
        osslsigncode sign \
            -pkcs12 "$CERT" \
            -pass "$CERT_PASS" \
            -n "VyDrill Team" \
            -t "$TIMESTAMP_URL" \
            -in "$msi" \
            -out "$msi.signed"
        mv -f "$msi.signed" "$msi"
    done
else
    echo "WARNING: --cert not given -- .msi files left unsigned" >&2
fi

echo ""
echo "==> Signing complete"
echo "    .deb   -> signed (check: dpkg-sig --verify <file>.deb)"
echo "    .tar.xz-> signed (check: gpg --verify <file>.tar.xz.asc)"
echo "    .msi   -> signed (check: osslsigncode verify -in <file>.msi)"

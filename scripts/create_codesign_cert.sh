#!/bin/bash
# Create a self-signed code signing certificate for local testing.
#
# The generated key pair is a *test* credential: the certificate is issued by
# itself and chains to no public trust root, so Windows will report the
# resulting signatures as untrusted.  Replace this with a certificate issued
# by a trusted CA (or a real Developer ID Application certificate on macOS)
# before publishing anything to end users.
#
# The private key, the .pfx and the .p12 files this script writes are ignored
# by git and must never be committed.  Their password is supplied by the
# caller -- never hardcoded and never committed.
#
# Usage:
#   ./scripts/create_codesign_cert.sh [--password <password>]
#
# The password is read from VYDRILL_CERT_PASS when it is set.  Otherwise the
# script prompts for it without echoing and uses the same value for the
# .pfx and the .p12.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CERT_DIR="${CERT_DIR:-$REPO_ROOT/certs}"

CERT_PASS="${VYDRILL_CERT_PASS:-}"

while [ $# -gt 0 ]; do
    case "$1" in
        --password) CERT_PASS="$2"; shift 2 ;;
        --cert-dir) CERT_DIR="$2"; shift 2 ;;
        -h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

if [ -z "$CERT_PASS" ]; then
    read -r -s -p "Password for the new certificate (min. 8 characters): " CERT_PASS
    echo
fi

if [ "${#CERT_PASS}" -lt 8 ]; then
    echo "ERROR: the certificate password must be at least 8 characters." >&2
    exit 1
fi

mkdir -p "$CERT_DIR"

# Create a self-signed certificate for code signing
#
# The certificate is valid for ten years.  A short-lived certificate would
# expire while the release artefacts it signed are still being distributed,
# and Windows reports an expired signer as an outright failure rather than
# as a warning.
openssl req -x509 -newkey rsa:4096 -sha256 \
  -keyout "$CERT_DIR/codesign.key" \
  -out "$CERT_DIR/codesign.crt" \
  -days 3650 \
  -nodes \
  -subj "/CN=VyDrill Code Signing/O=VyDrill Team/C=US" \
  -addext "keyUsage=digitalSignature" \
  -addext "extendedKeyUsage=codeSigning" 2>&1 | tail -5

# Create PFX for Windows (signtool)
openssl pkcs12 -export \
  -in "$CERT_DIR/codesign.crt" \
  -inkey "$CERT_DIR/codesign.key" \
  -out "$CERT_DIR/codesign.pfx" \
  -passout "pass:$CERT_PASS" \
  -name "VyDrill Code Signing" 2>&1 | tail -3

# Create P12 for Linux (osslsigncode)
openssl pkcs12 -export \
  -in "$CERT_DIR/codesign.crt" \
  -inkey "$CERT_DIR/codesign.key" \
  -out "$CERT_DIR/codesign.p12" \
  -passout "pass:$CERT_PASS" \
  -name "VyDrill Code Signing" 2>&1 | tail -3

chmod 600 "$CERT_DIR/codesign.key" "$CERT_DIR/codesign.pfx" "$CERT_DIR/codesign.p12"

echo "=== Certificates created in $CERT_DIR/ ==="
ls -la "$CERT_DIR/"
echo ""
echo "The private key, .pfx and .p12 files are ignored by git and must not be"
echo "committed or shared. The .crt file is the public certificate and is safe"
echo "to publish, but it is not trusted by any public certificate authority."

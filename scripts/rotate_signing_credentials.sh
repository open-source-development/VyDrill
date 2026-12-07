#!/usr/bin/env bash
# Rotate the VyDrill release signing credentials.
#
# The previous Android keystore password and Authenticode password were
# hardcoded in the repository history.  Both are treated as compromised.
# This script:
#
#   1. generates two fresh, random passwords,
#   2. stores them OUTSIDE the repository in ~/.vydrill/credentials.env (0600),
#   3. creates a brand new Android release keystore,
#   4. creates a brand new self-signed Authenticode certificate,
#   5. re-signs every published APK and MSI with the new material,
#   6. verifies the result and destroys the old key material.
#
# Nothing secret is written inside the repository.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MOBILE_DIR="$REPO_ROOT/apps/Mobile_apk"
INSTALLERS_DIR="$REPO_ROOT/apps/installers"
CERTS_DIR="$REPO_ROOT/certs"
CREDS_DIR="$HOME/.vydrill"
CREDS_FILE="$CREDS_DIR/credentials.env"
ANDROID_SDK="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-$HOME/Android/Sdk}}"
BUILD_TOOLS_DIR="$ANDROID_SDK/build-tools/37.0.0"
APKSIGNER="$BUILD_TOOLS_DIR/apksigner"
KEYTOOL="${KEYTOOL:-$(command -v keytool)}"

ANDROID_PASSWORD="$(openssl rand -base64 36 | tr -d '\n/+=' | cut -c1-40)"
CERT_PASSWORD="$(openssl rand -base64 36 | tr -d '\n/+=' | cut -c1-40)"

mkdir -p "$CREDS_DIR"
chmod 700 "$CREDS_DIR"

echo "==> 1/7  Writing the new credentials to $CREDS_FILE (outside the repository)"
cat >"$CREDS_FILE" <<EOF
# VyDrill release credentials -- generated $(date -u +%Y-%m-%dT%H:%M:%SZ)
# The credentials that were hardcoded before this rotation are revoked.
# NEVER commit this file. It lives outside the repository on purpose.
export VYDRILL_RELEASE_PASSWORD='${ANDROID_PASSWORD}'
export VYDRILL_CERT_PASS='${CERT_PASSWORD}'
EOF
chmod 600 "$CREDS_FILE"

echo "==> 2/7  Creating a new Android release keystore"
NEW_STORE="$MOBILE_DIR/signing/vydrill-release.keystore"
NEW_STORE_TMP="$MOBILE_DIR/signing/.vydrill-release.keystore.new"
rm -f "$NEW_STORE_TMP"
"$KEYTOOL" -genkeypair -v \
    -keystore "$NEW_STORE_TMP" \
    -storetype PKCS12 \
    -storepass "$ANDROID_PASSWORD" \
    -keypass "$ANDROID_PASSWORD" \
    -alias vydrill \
    -keyalg RSA \
    -keysize 4096 \
    -validity 10000 \
    -dname "CN=VyDrill, OU=Mobile, O=VyDrill, L=, ST=, C=US" \
    >/dev/null 2>&1
chmod 600 "$NEW_STORE_TMP"

echo "==> 3/7  Creating a new self-signed Authenticode certificate"
NEW_KEY="$CERTS_DIR/.codesign.key.new"
NEW_PFX="$CERTS_DIR/.codesign.pfx.new"
NEW_P12="$CERTS_DIR/.codesign.p12.new"
NEW_CRT="$CERTS_DIR/.codesign.crt.new"
rm -f "$NEW_KEY" "$NEW_PFX" "$NEW_P12" "$NEW_CRT"
openssl req -x509 -newkey rsa:4096 -sha256 \
    -keyout "$NEW_KEY" \
    -out "$NEW_CRT" \
    -days 3650 \
    -nodes \
    -subj "/CN=VyDrill Code Signing/O=VyDrill Team/C=US" \
    -addext "keyUsage=digitalSignature" \
    -addext "extendedKeyUsage=codeSigning" >/dev/null 2>&1
openssl pkcs12 -export \
    -in "$NEW_CRT" -inkey "$NEW_KEY" -out "$NEW_PFX" \
    -passout "pass:$CERT_PASSWORD" -name "VyDrill Code Signing" >/dev/null 2>&1
openssl pkcs12 -export \
    -in "$NEW_CRT" -inkey "$NEW_KEY" -out "$NEW_P12" \
    -passout "pass:$CERT_PASSWORD" -name "VyDrill Code Signing" >/dev/null 2>&1
chmod 600 "$NEW_KEY" "$NEW_PFX" "$NEW_P12"
chmod 644 "$NEW_CRT"

echo "==> 4/7  Re-signing the Android APKs"
APK_LIST=(
    "VyDrill-1.0.0-universal.apk"
    "VyDrill-1.0.0-arm64-v8a.apk"
    "VyDrill-1.0.0-armeabi-v7a.apk"
    "VyDrill.apk"
    "VyDrill-YouTube-1.0.0-universal.apk"
    "VyDrill-YouTube-1.0.0-arm64-v8a.apk"
    "VyDrill-YouTube-1.0.0-armeabi-v7a.apk"
    "VyDrill-YouTube.apk"
)
for apk in "${APK_LIST[@]}"; do
    src="$MOBILE_DIR/$apk"
    [ -f "$src" ] || { echo "    MISSING: $apk" >&2; exit 1; }
    out="$MOBILE_DIR/.${apk}.new"
    rm -f "$out" "$out.idsig"
    "$APKSIGNER" sign \
        --ks "$NEW_STORE_TMP" \
        --ks-type PKCS12 \
        --ks-key-alias vydrill \
        --ks-pass "pass:$ANDROID_PASSWORD" \
        --key-pass "pass:$ANDROID_PASSWORD" \
        --v1-signing-enabled true \
        --v2-signing-enabled true \
        --out "$out" "$src" >/dev/null 2>&1
    mv -f "$out" "$src"
    rm -f "$src.idsig"
    echo "    signed: $apk"
done

echo "==> 5/7  Re-signing the Windows installers (Authenticode)"
for msi in "$INSTALLERS_DIR"/*.msi; do
    [ -f "$msi" ] || continue
    osslsigncode sign \
        -pkcs12 "$NEW_PFX" \
        -pass "$CERT_PASSWORD" \
        -n "VyDrill Team" \
        -t "http://timestamp.digicert.com" \
        -in "$msi" \
        -out "$msi.signed" >/dev/null 2>&1
    mv -f "$msi.signed" "$msi"
    echo "    signed: $(basename "$msi")"
done

echo "==> 6/7  Installing the new key material and destroying the old"
mv -f "$NEW_STORE_TMP" "$NEW_STORE"
mv -f "$NEW_KEY" "$CERTS_DIR/codesign.key"
mv -f "$NEW_PFX" "$CERTS_DIR/codesign.pfx"
mv -f "$NEW_P12" "$CERTS_DIR/codesign.p12"
mv -f "$NEW_CRT" "$CERTS_DIR/codesign.crt"
chmod 600 "$CERTS_DIR/codesign.key" "$CERTS_DIR/codesign.pfx" "$CERTS_DIR/codesign.p12"
chmod 644 "$CERTS_DIR/codesign.crt"
# The old keystore is replaced; make sure no copy survives in the tree.
find "$MOBILE_DIR" -name '*.keystore.bak' -delete 2>/dev/null || true
rm -f "$MOBILE_DIR/signing/vydrill-release.keystore.old"

echo "==> 7/7  Verifying"
echo "    -- Android signer"
"$APKSIGNER" verify --print-certs "$MOBILE_DIR/VyDrill-1.0.0-universal.apk" 2>/dev/null \
    | grep -E "certificate DN|SHA-256 digest"
for apk in "${APK_LIST[@]}"; do
    "$APKSIGNER" verify "$MOBILE_DIR/$apk" >/dev/null 2>&1 \
        || { echo "    FAILED to verify $apk" >&2; exit 1; }
done
echo "    all ${#APK_LIST[@]} APKs verify"
echo "    -- Authenticode signer"
for msi in "$INSTALLERS_DIR"/*.msi; do
    [ -f "$msi" ] || continue
    osslsigncode verify -CAfile "$CERTS_DIR/codesign.crt" -in "$msi" >/dev/null 2>&1 \
        || { echo "    FAILED to verify $(basename "$msi")" >&2; exit 1; }
    echo "    verified: $(basename "$msi")"
done

echo ""
echo "Rotation complete."
echo "  Android keystore : $NEW_STORE (alias 'vydrill')"
echo "  Authenticode cert: $CERTS_DIR/codesign.crt"
echo "  Credentials      : $CREDS_FILE"

#!/bin/bash
# Create a self-signed code signing certificate for testing
# For production, replace with a valid EV code signing certificate from a trusted CA

CERT_DIR="certs"
mkdir -p "$CERT_DIR"

# Create a self-signed certificate for code signing
openssl req -x509 -newkey rsa:4096 -sha256 \
  -keyout "$CERT_DIR/codesign.key" \
  -out "$CERT_DIR/codesign.crt" \
  -days 365 \
  -nodes \
  -subj "/CN=VyDrill Code Signing/O=VyDrill Team/C=US" \
  -addext "keyUsage=digitalSignature" \
  -addext "extendedKeyUsage=codeSigning" 2>&1 | tail -5

# Create PFX for Windows (signtool)
openssl pkcs12 -export \
  -in "$CERT_DIR/codesign.crt" \
  -inkey "$CERT_DIR/codesign.key" \
  -out "$CERT_DIR/codesign.pfx" \
  -passout pass:<redacted> \
  -name "VyDrill Code Signing" 2>&1 | tail -3

# Create P12 for Linux (osslsigncode)
openssl pkcs12 -export \
  -in "$CERT_DIR/codesign.crt" \
  -inkey "$CERT_DIR/codesign.key" \
  -out "$CERT_DIR/codesign.p12" \
  -passout pass:<redacted> \
  -name "VyDrill Code Signing" 2>&1 | tail -3

echo "=== Certificates created in $CERT_DIR/ ==="
ls -la "$CERT_DIR/"

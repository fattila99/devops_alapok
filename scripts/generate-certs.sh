#!/usr/bin/env bash
# Helyi CA és szervertanúsítvány a TLS edge proxyhoz. Nem commitoljuk.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

# Git Bash alatt az openssl paramétereit ne alakítsa Windows-útvonallá.
export MSYS2_ARG_CONV_EXCL='*'
export MSYS_NO_PATHCONV=1

CERT_DIR="proxy/certs"
mkdir -p "$CERT_DIR"

if [[ -f "$CERT_DIR/ca.key" && -f "$CERT_DIR/server.key" && -f "$CERT_DIR/server.crt" ]]; then
    echo "Tanúsítványok már léteznek: $CERT_DIR (újragenerálás: töröld a mappát)"
    exit 0
fi

openssl req -x509 -newkey rsa:2048 -sha256 -days 365 -nodes \
    -keyout "$CERT_DIR/ca.key" -out "$CERT_DIR/ca.crt" \
    -subj "/CN=Kepmuhely Local CA/O=Kepmuhely" \
    -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,keyCertSign,cRLSign"

openssl req -newkey rsa:2048 -sha256 -nodes \
    -keyout "$CERT_DIR/server.key" -out "$CERT_DIR/server.csr" \
    -subj "/CN=localhost/O=Kepmuhely"

cat > "$CERT_DIR/server.ext" <<'EOF'
basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:localhost,IP:127.0.0.1
EOF

openssl x509 -req -sha256 -days 365 \
    -in "$CERT_DIR/server.csr" -CA "$CERT_DIR/ca.crt" -CAkey "$CERT_DIR/ca.key" -CAcreateserial \
    -out "$CERT_DIR/server.crt" -extfile "$CERT_DIR/server.ext"

rm -f "$CERT_DIR/server.csr" "$CERT_DIR/server.ext"
chmod 600 "$CERT_DIR"/*.key 2>/dev/null || true
echo "Kész: $CERT_DIR/server.crt (CA: $CERT_DIR/ca.crt)"

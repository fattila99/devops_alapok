#!/usr/bin/env bash
# Visszaállítás az előző Helm-revízióra, majd felhasználói ellenőrzés.
# Használat: bash scripts/rollback.sh staging [revízió]
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

NAMESPACE="${1:-staging}"
REVISION="${2:-}"
BASE_URL="${BASE_URL:-http://127.0.0.1:28080}"
RELEASE="kepmuhely"

if [[ -n "$REVISION" ]]; then
    helm rollback "$RELEASE" "$REVISION" -n "$NAMESPACE" --wait --timeout 2m
else
    helm rollback "$RELEASE" -n "$NAMESPACE" --wait --timeout 2m
fi
helm status "$RELEASE" -n "$NAMESPACE" --show-resources | head -n 20
echo "Visszaállítás kész; füstpróba a(z) $BASE_URL címen"
BASE_URL="$BASE_URL" bash scripts/smoke.sh

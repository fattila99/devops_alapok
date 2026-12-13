#!/usr/bin/env bash
# Füstpróba a fő felhasználói útvonalon (curl + JSON-olvasás).
# A Python interpreter a PYTHON környezeti változóval adható meg; ha nincs,
# python3/python/py közül választunk.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

BASE_URL="${BASE_URL:-http://127.0.0.1:8080}"
FIXTURE="${FIXTURE:-load/fixtures/alap.png}"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

find_python() {
    if [[ -n "${PYTHON:-}" ]]; then
        printf '%s' "$PYTHON"
        return 0
    fi
    local candidate
    for candidate in python3 python py; do
        if command -v "$candidate" > /dev/null 2>&1 \
            && "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' > /dev/null 2>&1; then
            printf '%s' "$candidate"
            return 0
        fi
    done
    return 1
}

PYTHON_BIN="$(find_python)" || {
    echo "SMOKE FAIL: nem található Python 3.8+ (állítsd be a PYTHON változót)" >&2
    exit 2
}

# Helyi, önaláírt tanúsítványhoz: SMOKE_INSECURE=1
CURL_FLAGS=(-fsS)
if [[ "${SMOKE_INSECURE:-0}" == "1" ]]; then
    CURL_FLAGS+=(-k)
fi

fail() {
    echo "SMOKE FAIL: $*" >&2
    exit 1
}

read_state() {
    "$PYTHON_BIN" - "$1" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding="utf-8"))["state"])
PY
}

echo "1/6 életjel"
curl "${CURL_FLAGS[@]}" "$BASE_URL/healthz" | grep -q '"ok"' || fail "healthz"
echo "2/6 készenlét"
curl "${CURL_FLAGS[@]}" "$BASE_URL/readyz" | grep -q '"ready"' || fail "readyz"
echo "3/6 feltöltés"
STATUS="$(curl "${CURL_FLAGS[@]}" -o "$TMP_DIR/job.json" -w '%{http_code}' \
    -X POST --data-binary "@$FIXTURE" -H 'Content-Type: image/png' \
    "$BASE_URL/api/v1/jobs?filename=smoke.png&preset=balanced")"
case "$STATUS" in
    200 | 202) ;;
    *) fail "feltöltés HTTP $STATUS" ;;
esac
JOB_ID="$("$PYTHON_BIN" - "$TMP_DIR/job.json" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding="utf-8"))["id"])
PY
)"
echo "4/6 feldolgozás (${JOB_ID})"
STATE=""
for _ in $(seq 1 150); do
    curl "${CURL_FLAGS[@]}" "$BASE_URL/api/v1/jobs/$JOB_ID" -o "$TMP_DIR/job.json" 2>/dev/null || true
    STATE="$(read_state "$TMP_DIR/job.json" 2>/dev/null || echo ismeretlen)"
    [[ "$STATE" == "ready" ]] && break
    sleep 0.2
done
[[ "$STATE" == "ready" ]] || fail "a feladat állapota: $STATE"
echo "5/6 letöltés"
curl "${CURL_FLAGS[@]}" -o "$TMP_DIR/preview.webp" "$BASE_URL/api/v1/jobs/$JOB_ID/files/preview" || fail "preview letöltés"
echo "6/6 WebP ellenőrzés"
head -c 4 "$TMP_DIR/preview.webp" | grep -q "RIFF" || fail "a preview nem WebP"
echo "SMOKE OK: $BASE_URL (job: $JOB_ID, preview: $(wc -c < "$TMP_DIR/preview.webp") bájt)"

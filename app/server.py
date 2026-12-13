"""HTTP API, webes felület, metrikák és a háttér-feldolgozó szál.

Egy folyamat szolgálja ki az API-t és dolgozza fel a képeket. A feldolgozás
külön szálon fut, így a feltöltés nem vár a WebP-kódolásra; a folyamat
újraindításakor a félbeszakadt feladatok visszakerülnek a sorba
(`storage.requeue_processing`), ez a helyreállítási mechanizmus.
"""

from __future__ import annotations

import hashlib
import json
import re
import signal
import sqlite3
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, quote, urlparse

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from app import __version__, processing
from app.config import Config
from app.domain import DEFAULT_PRESET, DOWNLOADABLE_VARIANTS, PRESETS, human_bytes, preset, sanitize_filename
from app.errors import ApiError, ConfigError, JobError
from app.storage import STATES, Storage

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}

# -- metrikák ------------------------------------------------------------

HTTP_REQUESTS = Counter("kepmuhely_http_requests_total", "HTTP kérések száma", ["method", "route", "status"])
HTTP_SECONDS = Histogram("kepmuhely_http_request_seconds", "HTTP kérés időtartama", ["method", "route"])
UPLOADS = Counter("kepmuhely_uploads_total", "Feltöltési kísérletek", ["preset", "result"])
UPLOAD_BYTES = Counter("kepmuhely_upload_bytes_total", "Feltöltött bájtok")
PROCESSING = Histogram("kepmuhely_processing_seconds", "Feldolgozás időtartama", ["preset"])
JOBS = Gauge("kepmuhely_jobs", "Feladatok állapot szerint", ["state"])
STORAGE_BYTES = Gauge("kepmuhely_storage_bytes", "Tárolt bájtok összesen")
STORAGE_RATIO = Gauge("kepmuhely_storage_usage_ratio", "A tárolási kvóta használati aránya")
QUEUE_AGE = Gauge("kepmuhely_queue_oldest_seconds", "A legrégebbi várakozó feladat kora")
BUILD_INFO = Gauge("kepmuhely_build_info", "Build információ", ["version", "revision"])

_LOG_LEVELS = {"debug": 10, "info": 20, "warning": 30, "error": 40}
_MIN_LEVEL = _LOG_LEVELS["info"]


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def log(level: str, event: str, **fields: Any) -> None:
    """Egy soros, strukturált JSON napló (a séma a docs/uzemeltetes.md-ben)."""
    if _LOG_LEVELS.get(level, 20) < _MIN_LEVEL:
        return
    record = {"ts": _stamp(), "level": level, "service": "kepmuhely", "event": event}
    record.update(fields)
    print(json.dumps(record, ensure_ascii=False, default=str), flush=True)


def set_log_level(level: str) -> None:
    global _MIN_LEVEL
    _MIN_LEVEL = _LOG_LEVELS.get(level, 20)


# -- válasz objektum -----------------------------------------------------

@dataclass
class Response:
    status: int
    body: bytes = b""
    content_type: str = "application/json; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)

    @classmethod
    def json(cls, status: int, payload: Mapping[str, Any], headers: dict[str, str] | None = None) -> "Response":
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return cls(status=status, body=body, headers=headers or {})

    @classmethod
    def empty(cls, status: int) -> "Response":
        return cls(status=status, body=b"", content_type="text/plain; charset=utf-8")


def _error_response(exc: ApiError, request_id: str) -> Response:
    payload = {"error": exc.reason, "message": exc.message, "detail": exc.detail, "request_id": request_id}
    return Response.json(exc.status, payload, headers=dict(exc.headers))


# -- alkalmazás ----------------------------------------------------------

ROUTES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("GET", "home", re.compile(r"^/$")),
    ("GET", "favicon", re.compile(r"^/favicon\.svg$")),
    ("GET", "static_file", re.compile(r"^/static/(?P<name>[A-Za-z0-9._-]+)$")),
    ("GET", "healthz", re.compile(r"^/healthz$")),
    ("GET", "readyz", re.compile(r"^/readyz$")),
    ("GET", "metrics", re.compile(r"^/metrics$")),
    ("GET", "meta", re.compile(r"^/api/v1/meta$")),
    ("GET", "stats", re.compile(r"^/api/v1/stats$")),
    ("GET", "list_jobs", re.compile(r"^/api/v1/jobs$")),
    ("POST", "create_job", re.compile(r"^/api/v1/jobs$")),
    ("GET", "get_job", re.compile(r"^/api/v1/jobs/(?P<job_id>[0-9a-f]{32})$")),
    ("POST", "retry_job", re.compile(r"^/api/v1/jobs/(?P<job_id>[0-9a-f]{32})/retry$")),
    ("DELETE", "delete_job", re.compile(r"^/api/v1/jobs/(?P<job_id>[0-9a-f]{32})$")),
    (
        "GET",
        "download_file",
        re.compile(r"^/api/v1/jobs/(?P<job_id>[0-9a-f]{32})/files/(?P<variant>original|thumb|preview|full)$"),
    ),
)
JOB_ID = re.compile(r"^[0-9a-f]{32}$")


class App:
    """A HTTP réteg és a feldolgozó szál együttese (tesztekből is így indul)."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.storage = Storage(config)
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._fault_used = False
        set_log_level(config.log_level)
        BUILD_INFO.labels(version=config.version, revision=config.revision).set(1)

    # -- életciklus ------------------------------------------------------

    def start(self) -> None:
        requeued = self.storage.requeue_processing()
        if requeued:
            log("warning", "jobs_requeued_after_restart", count=requeued)
        self._stop.clear()
        self._worker = threading.Thread(target=self._worker_loop, name="kepmuhely-worker", daemon=True)
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        if self._worker is not None:
            self._worker.join(timeout=15)
            self._worker = None

    def worker_alive(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    # -- háttérfeldolgozás ----------------------------------------------

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                job = self.storage.claim_next()
            except Exception as exc:  # az adatbázis hibája ne állítsa le a szálat
                log("error", "worker_claim_failed", error=repr(exc))
                self._stop.wait(self.config.poll_seconds)
                continue
            if job is None:
                self._stop.wait(self.config.poll_seconds)
                continue
            self._process_job(job)

    def _process_job(self, job: Mapping[str, Any]) -> None:
        job_id = str(job["id"])
        preset_name = str(job["preset"])
        started = time.perf_counter()
        log("info", "job_claimed", job_id=job_id, preset=preset_name, attempts=job["attempts"])
        try:
            if self.config.processing_delay_ms:
                self._stop.wait(self.config.processing_delay_ms / 1000)
            if self.config.fault == "fail-once" and not self._fault_used:
                self._fault_used = True
                raise JobError("injected_process_error", "Szándékos hibainjektálás a helyreállítási gyakorlathoz.", retryable=True)
            source = self.storage.blob_path(job_id, str(job["original_file"]))
            variants, width, height = processing.process_file(source, preset_name, self.config.max_pixels, job_id)
            for variant in variants:
                self.storage.write_blob(job_id, variant.filename, variant.data)
            self.storage.complete_job(job_id, [variant.as_dict() for variant in variants], width, height)
            elapsed = time.perf_counter() - started
            PROCESSING.labels(preset=preset_name).observe(elapsed)
            log("info", "job_completed", job_id=job_id, preset=preset_name, duration_ms=round(elapsed * 1000, 1))
        except JobError as exc:
            self.storage.fail_job(job_id, exc.reason, exc.message)
            PROCESSING.labels(preset=preset_name).observe(time.perf_counter() - started)
            log("warning", "job_failed", job_id=job_id, reason=exc.reason, retryable=exc.retryable)
        except Exception as exc:  # nem várt hiba: a feladat failed lesz, a szolgáltatás tovább él
            self.storage.fail_job(job_id, "processing_failed", "Váratlan feldolgozási hiba történt.")
            log("error", "job_crashed", job_id=job_id, error=repr(exc))

    # -- válasz építőelemek ---------------------------------------------

    def _job_payload(self, job: Mapping[str, Any], *, deduplicated: bool = False) -> dict[str, Any]:
        job_id = str(job["id"])
        files = {
            "self": f"/api/v1/jobs/{job_id}",
            "original": f"/api/v1/jobs/{job_id}/files/original",
        }
        variants = []
        for variant in job["variants"]:
            item = dict(variant)
            item["url"] = f"/api/v1/jobs/{job_id}/files/{item['name']}"
            files[str(item["name"])] = item["url"]
            variants.append(item)
        payload: dict[str, Any] = {
            "id": job_id,
            "state": job["state"],
            "preset": job["preset"],
            "filename": job["filename"],
            "content_type": job["content_type"],
            "size": job["size"],
            "sha256": job["sha256"],
            "width": job["width"],
            "height": job["height"],
            "created_at": job["created_at"],
            "updated_at": job["updated_at"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
            "attempts": job["attempts"],
            "variants": variants,
            "files": files,
            "deduplicated": deduplicated,
        }
        if job["state"] == "failed":
            payload["error"] = {"reason": job["reason"], "message": job["error"]}
        return payload

    def _refresh_gauges(self) -> None:
        try:
            for state, total in self.storage.counts().items():
                JOBS.labels(state=state).set(total)
            usage = self.storage.usage_bytes()
            STORAGE_BYTES.set(usage)
            STORAGE_RATIO.set(min(1.0, usage / self.config.max_storage_bytes) if self.config.max_storage_bytes else 0.0)
            QUEUE_AGE.set(self.storage.queue_age_seconds() or 0)
        except Exception as exc:
            log("warning", "metrics_refresh_failed", error=repr(exc))

    # -- útvonalak -------------------------------------------------------

    def home(self) -> Response:
        return self._static("index.html")

    def favicon(self) -> Response:
        return self._static("favicon.svg")

    def static_file(self, name: str) -> Response:
        return self._static(name)

    def _static(self, name: str) -> Response:
        target = STATIC_DIR / name
        if "/" in name or "\\" in name or not target.is_file():
            raise ApiError(404, "not_found", "A kért fájl nem található.")
        data = target.read_bytes()
        return Response(200, data, STATIC_TYPES.get(Path(name).suffix, "application/octet-stream"))

    def healthz(self) -> Response:
        return Response.json(200, {"status": "ok", "version": self.config.version})

    def readyz(self) -> Response:
        try:
            self.storage.counts()
        except Exception as exc:
            log("error", "readiness_failed", error=repr(exc))
            return Response.json(503, {"status": "unavailable", "reason": "storage_unavailable"})
        if not self.worker_alive():
            return Response.json(503, {"status": "unavailable", "reason": "worker_not_running"})
        return Response.json(200, {"status": "ready"})

    def metrics(self) -> Response:
        self._refresh_gauges()
        return Response(200, generate_latest(), CONTENT_TYPE_LATEST)

    def meta(self) -> Response:
        return Response.json(
            200,
            {
                "version": self.config.version,
                "revision": self.config.revision,
                "presets": {name: definition.as_dict() for name, definition in PRESETS.items()},
                "downloadable_variants": list(DOWNLOADABLE_VARIANTS),
                "limits": self.config.public_dict(),
                "processing_delay_ms": self.config.processing_delay_ms,
            },
        )

    def stats(self) -> Response:
        counts = self.storage.counts()
        usage = self.storage.usage_bytes()
        return Response.json(
            200,
            {
                "jobs": counts,
                "total_jobs": sum(counts.values()),
                "storage_bytes": usage,
                "storage_bytes_human": human_bytes(usage),
                "queue_oldest_seconds": round(self.storage.queue_age_seconds() or 0, 2),
                "max_storage_bytes": self.config.max_storage_bytes,
                "limits": self.config.public_dict(),
            },
        )

    def list_jobs(self, query: Mapping[str, list[str]]) -> Response:
        state = (query.get("state") or [None])[0]
        if state and state not in STATES:
            raise ApiError(400, "invalid_state", f"Ismeretlen állapot: {state!r}. Érvényes: {', '.join(STATES)}.")
        limit = _query_int(query, "limit", 20, 1, 100)
        offset = _query_int(query, "offset", 0, 0, 100_000)
        jobs = self.storage.list_jobs(state=state, limit=limit, offset=offset)
        return Response.json(200, {"jobs": [self._job_payload(job) for job in jobs], "counts": self.storage.counts()})

    def get_job(self, job_id: str) -> Response:
        job = self.storage.get_job(job_id)
        if job is None:
            raise ApiError(404, "not_found", "A feladat nem található.")
        return Response.json(200, self._job_payload(job))

    def create_job(self, query: Mapping[str, list[str]], body: bytes, headers: Mapping[str, str]) -> Response:
        preset_name = (query.get("preset") or [DEFAULT_PRESET])[0]
        definition = preset(preset_name)
        declared = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
        filename = sanitize_filename((query.get("filename") or [None])[0])
        try:
            image_format, mime, width, height = processing.inspect(body)
        except JobError as exc:
            UPLOADS.labels(preset=definition.name, result="rejected").inc()
            status = 415 if exc.reason in {"unsupported_image", "corrupt_image"} else 400
            raise ApiError(status, exc.reason, exc.message) from exc
        if len(body) > self.config.max_upload_bytes:
            UPLOADS.labels(preset=definition.name, result="rejected").inc()
            raise ApiError(413, "upload_too_large", f"A fájl nagyobb a megengedett {self.config.max_upload_bytes} bájtnál.")
        if declared and declared not in {mime, "application/octet-stream"}:
            UPLOADS.labels(preset=definition.name, result="rejected").inc()
            raise ApiError(415, "content_type_mismatch", f"A deklarált típus ({declared}) nem egyezik a felismert formátummal ({mime}).")
        if width * height > self.config.max_pixels:
            UPLOADS.labels(preset=definition.name, result="rejected").inc()
            raise ApiError(400, "image_too_large", f"A kép {width}×{height} mérete meghaladja a {self.config.max_pixels} pixeles limitet.")
        sha256 = hashlib.sha256(body).hexdigest()
        duplicate = self.storage.find_duplicate(sha256, definition.name)
        if duplicate is not None:
            UPLOADS.labels(preset=definition.name, result="deduplicated").inc()
            return Response.json(200, self._job_payload(duplicate, deduplicated=True))
        if self.storage.usage_bytes() + len(body) > self.config.max_storage_bytes:
            raise ApiError(507, "storage_full", "A tárolási kvóta betelt; törölj néhány feladatot.")
        job_id = uuid.uuid4().hex
        original_file = f"original.{processing.FORMAT_INFO[image_format][0]}"
        try:
            self.storage.write_blob(job_id, original_file, body)
        except OSError as exc:
            log("error", "blob_write_failed", job_id=job_id, error=repr(exc))
            raise ApiError(500, "storage_write_failed", "A kép írása a tárolóba nem sikerült.") from exc
        try:
            job = self.storage.create_job(
                job_id=job_id,
                preset=definition.name,
                filename=filename,
                content_type=mime,
                size=len(body),
                sha256=sha256,
                width=width,
                height=height,
                original_file=original_file,
            )
        except sqlite3.IntegrityError:
            # Versenyhelyzet: közben egy másik kérés ugyanezt a fájlt töltötte fel.
            self.storage.delete_job(job_id)
            duplicate = self.storage.find_duplicate(sha256, definition.name)
            if duplicate is None:
                raise
            UPLOADS.labels(preset=definition.name, result="deduplicated").inc()
            return Response.json(200, self._job_payload(duplicate, deduplicated=True))
        UPLOADS.labels(preset=definition.name, result="accepted").inc()
        UPLOAD_BYTES.inc(len(body))
        log("info", "job_created", job_id=job_id, preset=definition.name, bytes=len(body), filename=filename)
        return Response.json(202, self._job_payload(job), headers={"Location": f"/api/v1/jobs/{job_id}"})

    def retry_job(self, job_id: str) -> Response:
        job = self.storage.get_job(job_id)
        if job is None:
            raise ApiError(404, "not_found", "A feladat nem található.")
        if job["state"] != "failed":
            raise ApiError(409, "not_retryable", "Csak sikertelen feladat próbálható újra.")
        updated = self.storage.retry_job(job_id)
        log("info", "job_retry_requested", job_id=job_id)
        return Response.json(202, self._job_payload(updated or job))

    def delete_job(self, job_id: str) -> Response:
        job = self.storage.get_job(job_id)
        if job is None:
            raise ApiError(404, "not_found", "A feladat nem található.")
        if job["state"] == "processing":
            raise ApiError(409, "job_processing", "Feldolgozás alatt álló feladat nem törölhető.")
        self.storage.delete_job(job_id)
        log("info", "job_deleted", job_id=job_id)
        return Response.empty(204)

    def download_file(self, job_id: str, variant: str, headers: Mapping[str, str]) -> Response:
        job = self.storage.get_job(job_id)
        if job is None:
            raise ApiError(404, "not_found", "A feladat nem található.")
        if variant == "original":
            filename = str(job["original_file"])
            content_type = str(job["content_type"])
            download_name = str(job["filename"])
        else:
            match = next((item for item in job["variants"] if item["name"] == variant), None)
            if match is None:
                raise ApiError(404, "variant_not_ready", f"A(z) {variant!r} származék még nem készült el.")
            filename = str(match["filename"])
            content_type = str(match["content_type"])
            download_name = filename
        path = self.storage.blob_path(job_id, filename)
        if not path.is_file():
            raise ApiError(404, "not_found", "A fájl nem található a tárolóban.")
        data = path.read_bytes()
        headers_out = {
            "Content-Disposition": f"attachment; filename=\"{_ascii_name(download_name)}\"; filename*=UTF-8''{quote(download_name)}",
            "ETag": f'"{hashlib.sha256(data).hexdigest()}"',
            "Cache-Control": "private, max-age=60",
        }
        if headers.get("If-None-Match") in {headers_out["ETag"], "*"}:
            return Response(304, b"", content_type, headers_out)
        return Response(200, data, content_type, headers_out)


def _query_int(query: Mapping[str, list[str]], name: str, default: int, minimum: int, maximum: int) -> int:
    raw = (query.get(name) or [None])[0]
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(str(raw))
    except ValueError as exc:
        raise ApiError(400, "invalid_parameter", f"A(z) {name} egész számot vár.") from exc
    if not minimum <= value <= maximum:
        raise ApiError(400, "invalid_parameter", f"A(z) {name} a {minimum}..{maximum} tartományban lehet.")
    return value


def _ascii_name(name: str) -> str:
    cleaned = name.encode("ascii", "ignore").decode("ascii").replace('"', "").strip()
    return cleaned or "kep"


# -- HTTP kiszolgáló -----------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "Kepmuhely/" + __version__
    protocol_version = "HTTP/1.1"

    @property
    def app(self) -> App:
        return self.server.app  # type: ignore[attr-defined]

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        started = time.perf_counter()
        request_id = self.headers.get("X-Request-ID") or uuid.uuid4().hex
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query, keep_blank_values=True)
        route_name = "-"
        body_read = False
        try:
            route_name, params = self._match(parsed.path, method)
            body = self._read_body(route_name, method)
            body_read = method == "POST"
            response = self._invoke(route_name, params, query, body)
        except ApiError as exc:
            response = _error_response(exc, request_id)
            if not body_read:
                self.close_connection = True
        except Exception as exc:  # a kiszolgáló ne szálljon el egy hibás kéréstől sem
            log("error", "request_crashed", request_id=request_id, path=parsed.path, error=repr(exc))
            response = _error_response(ApiError(500, "internal_error", "Váratlan szerverhiba."), request_id)
        elapsed = time.perf_counter() - started
        HTTP_REQUESTS.labels(method=method, route=route_name, status=str(response.status)).inc()
        HTTP_SECONDS.labels(method=method, route=route_name).observe(elapsed)
        log(
            "info" if response.status < 500 else "error",
            "http_request",
            request_id=request_id,
            method=method,
            route=route_name,
            status=response.status,
            duration_ms=round(elapsed * 1000, 1),
        )
        self._send(response, request_id)

    def _match(self, path: str, method: str) -> tuple[str, Mapping[str, str]]:
        allowed: list[str] = []
        for route_method, name, pattern in ROUTES:
            match = pattern.match(path)
            if not match:
                continue
            if route_method != method:
                allowed.append(route_method)
                continue
            return name, match.groupdict()
        if allowed:
            raise ApiError(
                405,
                "method_not_allowed",
                f"A(z) {path} útvonalon nem támogatott metódus: {method}.",
                headers={"Allow": ", ".join(sorted(set(allowed)))},
            )
        raise ApiError(404, "not_found", f"Ismeretlen útvonal: {path}.")

    def _invoke(self, name: str, params: Mapping[str, str], query: Mapping[str, list[str]], body: bytes) -> Response:
        app = self.app
        if name == "home":
            return app.home()
        if name == "favicon":
            return app.favicon()
        if name == "static_file":
            return app.static_file(params["name"])
        if name == "healthz":
            return app.healthz()
        if name == "readyz":
            return app.readyz()
        if name == "metrics":
            return app.metrics()
        if name == "meta":
            return app.meta()
        if name == "stats":
            return app.stats()
        if name == "list_jobs":
            return app.list_jobs(query)
        if name == "create_job":
            return app.create_job(query, body, self.headers)
        if name == "get_job":
            return app.get_job(params["job_id"])
        if name == "retry_job":
            return app.retry_job(params["job_id"])
        if name == "delete_job":
            return app.delete_job(params["job_id"])
        if name == "download_file":
            return app.download_file(params["job_id"], params["variant"], self.headers)
        raise ApiError(404, "not_found", "Ismeretlen útvonal.")

    def _read_body(self, route_name: str, method: str) -> bytes:
        if method != "POST":
            return b""
        if self.headers.get("Transfer-Encoding"):
            raise ApiError(411, "length_required", "Chunked kérés nem támogatott; adj meg Content-Length fejlécet.")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ApiError(411, "length_required", "Hiányzik a Content-Length fejléc.")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ApiError(400, "invalid_content_length", "Érvénytelen Content-Length fejléc.") from exc
        if length < 0:
            raise ApiError(400, "invalid_content_length", "Érvénytelen Content-Length fejléc.")
        limit = self.app.config.max_upload_bytes if route_name == "create_job" else 1024 * 1024
        if length > limit:
            # A kliens csak akkor tudja elolvasni a 413-as választ, ha a testét
            # eldobjuk; különben a még írásban lévő kapcsolat megszakad.
            try:
                self.rfile.read(min(length, 1024 * 1024))
            except OSError:
                self.close_connection = True
            raise ApiError(413, "upload_too_large", f"A kérés teste nagyobb a megengedett {limit} bájtnál.")
        return self.rfile.read(length) if length else b""

    def _send(self, response: Response, request_id: str) -> None:
        payload = response.body
        self.send_response(int(response.status))
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Request-ID", request_id)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        for name, value in response.headers.items():
            self.send_header(name, value)
        self.end_headers()
        if payload:
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    def log_message(self, format: str, *args: Any) -> None:  # a saját JSON naplónk váltja ki
        return


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], app: App) -> None:
        self.app = app
        super().__init__(address, Handler)


def make_server(app: App, host: str | None = None, port: int | None = None) -> Server:
    return Server((app.config.host if host is None else host, app.config.port if port is None else int(port)), app)


def main(argv: list[str] | None = None) -> int:
    try:
        config = Config.from_env().ensure_dirs()
    except ConfigError as exc:
        print(f"konfigurációs hiba: {exc}", file=sys.stderr)
        return 2
    app = App(config)
    try:
        server = make_server(app)
    except OSError as exc:
        print(f"a kiszolgáló nem indítható a(z) {config.host}:{config.port} címen: {exc}", file=sys.stderr)
        return 2
    app.start()
    log("info", "server_started", host=config.host, port=config.port, version=config.version, revision=config.revision)

    def shutdown(signum: int, _frame: Any) -> None:
        log("info", "shutdown_started", signal=signum)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        app.stop()
        server.server_close()
        log("info", "server_stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

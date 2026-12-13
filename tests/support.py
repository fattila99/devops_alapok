"""Közös teszt-segédek: ideiglenes adatkönyvtár, futó szerver, HTTP hívások."""

from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping

from PIL import Image

from app.config import Config
from app.server import App, make_server


def _bind_server(app: App) -> Any:
    """Szabad portra kötés; Windows alatt a Hyper-V által lefoglalt porttartomány
    miatt a 0-s port ritkán elutasítható, ezért néhányszor újrapróbáljuk."""
    last_error: OSError | None = None
    for _ in range(25):
        try:
            return make_server(app, "127.0.0.1", 0)
        except OSError as exc:  # pragma: no cover - platformfüggő
            last_error = exc
            time.sleep(0.02)
    raise last_error  # type: ignore[misc]



def image_bytes(
    image_format: str = "PNG",
    size: tuple[int, int] = (640, 480),
    color: tuple[int, int, int] = (40, 120, 200),
) -> bytes:
    image = Image.new("RGB", size, color)
    buffer = io.BytesIO()
    image.save(buffer, format=image_format)
    return buffer.getvalue()


def noisy_png_bytes(size: tuple[int, int] = (200, 200)) -> bytes:
    """Nehezen tömöríthető PNG, hogy a feltöltési limitet valódi bájtokkal lehessen tesztelni."""
    pixels = os.urandom(size[0] * size[1] * 3)
    image = Image.frombytes("RGB", size, pixels)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def config_for(data_dir: Path, **overrides: object) -> Config:
    env: dict[str, str] = {
        "KEPMUHELY_DATA_DIR": str(data_dir),
        "KEPMUHELY_LOG_LEVEL": "error",
        "KEPMUHELY_POLL_SECONDS": "0.05",
    }
    env.update({key: str(value) for key, value in overrides.items()})
    return Config.from_env(env)


class TestServer:
    """Egy App + HTTP szerver + munkaszál ideiglenes adatkönyvtárral."""

    def __init__(self, **overrides: object) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="kepmuhely-test-")
        self.data_dir = Path(self._temp.name)
        self.config = config_for(self.data_dir, **overrides)
        self.app = App(self.config)
        self.server = _bind_server(self.app)
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.app.start()
        self._thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.app.stop()
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5)
        self._temp.cleanup()


@contextmanager
def running_server(**overrides: object) -> Iterator[TestServer]:
    server = TestServer(**overrides)
    try:
        yield server
    finally:
        server.close()


def request(
    server: TestServer,
    method: str,
    path: str,
    body: bytes | None = None,
    headers: Mapping[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    url = path if path.startswith("http") else server.base_url + path
    request_object = urllib.request.Request(url, data=body, method=method, headers=dict(headers or {}))
    try:
        with urllib.request.urlopen(request_object, timeout=15) as response:
            return int(response.status), dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return int(error.code), dict(error.headers), error.read()


def request_json(
    server: TestServer,
    method: str,
    path: str,
    body: bytes | None = None,
    headers: Mapping[str, str] | None = None,
) -> tuple[int, dict[str, str], Any]:
    status, response_headers, raw = request(server, method, path, body, headers)
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        payload = raw
    return status, response_headers, payload


def upload(
    server: TestServer,
    data: bytes,
    *,
    filename: str = "kep.png",
    preset: str = "balanced",
    content_type: str | None = None,
) -> tuple[int, dict[str, str], Any]:
    query = urllib.parse.urlencode({"filename": filename, "preset": preset})
    return request_json(
        server,
        "POST",
        f"/api/v1/jobs?{query}",
        data,
        {"Content-Type": content_type or "image/png"},
    )


def wait_for_job(server: TestServer, job_id: str, states: tuple[str, ...], timeout: float = 15.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    payload: dict[str, Any] = {}
    while time.monotonic() < deadline:
        status, _headers, payload = request_json(server, "GET", f"/api/v1/jobs/{job_id}")
        if status == 200 and payload.get("state") in states:
            return payload
        time.sleep(0.05)
    raise AssertionError(f"A(z) {job_id} feladat nem érte el a(z) {states} állapotot; utolsó válasz: {payload}")

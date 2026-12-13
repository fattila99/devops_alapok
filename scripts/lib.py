"""Közös segédek a futtatható ellenőrző szkriptekhez.

Csak a nyilvános HTTP API-t, a Pillow-t és a Python standard könyvtárát használja,
ezért a `scripts/e2e.py` és a `scripts/incident.py` ugyanazt a klienslogikát kapja.
"""

from __future__ import annotations

import io
import json
import os
import random
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from PIL import Image
except ImportError:  # pragma: no cover - a CI a requirements.txt-t telepíti
    Image = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parent.parent
WEBP_MAGIC = b"RIFF"

if hasattr(sys.stdout, "reconfigure"):  # a Windows konzol kódlapja ne törje el a magyar szöveget
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


class CheckFailed(AssertionError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def request(
    base_url: str,
    method: str,
    path: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    request_object = urllib.request.Request(base_url + path, data=body, method=method, headers=dict(headers or {}))
    try:
        with urllib.request.urlopen(request_object, timeout=20) as response:
            return int(response.status), dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return int(error.code), dict(error.headers), error.read()


def json_request(
    base_url: str,
    method: str,
    path: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], Any]:
    status, response_headers, raw = request(base_url, method, path, body, headers)
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        payload = raw
    return status, response_headers, payload


def make_image(width: int = 240, height: int = 180) -> bytes:
    """Zajjal kitöltött PNG: minden futásban más a tartalom, de a méret kicsi."""
    if Image is None:
        raise CheckFailed("A Pillow nincs telepítve; futtasd: python -m pip install -r requirements.txt")
    rng = random.Random()
    pixels = bytes(rng.getrandbits(8) for _ in range(width * height * 3))
    image = Image.frombytes("RGB", (width, height), pixels)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_health(base_url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    last_error = "nincs válasz"
    while time.monotonic() < deadline:
        try:
            status, _headers, _raw = request(base_url, "GET", "/healthz")
            if status == 200:
                return
            last_error = f"HTTP {status}"
        except (urllib.error.URLError, ConnectionError, OSError) as exc:
            last_error = str(exc)
        time.sleep(0.2)
    raise CheckFailed(f"A szerver nem indult el {timeout:.0f} s alatt: {last_error}")


def wait_for_job(base_url: str, job_id: str, states: tuple[str, ...], timeout: float = 45.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    payload: dict[str, Any] = {}
    last_error = ""
    while time.monotonic() < deadline:
        try:
            status, _headers, payload = json_request(base_url, "GET", f"/api/v1/jobs/{job_id}")
        except (urllib.error.URLError, ConnectionError, OSError) as exc:
            # Újrainduló szolgáltatás esetén átmenetileg nincs válasz.
            last_error = str(exc)
            time.sleep(0.2)
            continue
        if status == 200 and payload.get("state") in states:
            return payload
        time.sleep(0.2)
    suffix = f" utolsó hiba: {last_error}" if last_error else ""
    raise CheckFailed(f"A(z) {job_id} feladat nem érte el a(z) {states} állapotot; utolsó: {payload.get('state')}{suffix}")


def upload(base_url: str, image: bytes, preset: str = "balanced") -> dict[str, Any]:
    status, _headers, payload = json_request(
        base_url, "POST", f"/api/v1/jobs?filename=incident.png&preset={preset}", image, {"Content-Type": "image/png"}
    )
    if status not in (200, 202):
        raise CheckFailed(f"a feltöltés nem sikerült: HTTP {status} {payload}")
    return payload


class LocalServer:
    """`python -m app.server` gyermekfolyamat ideiglenes adatkönyvtárral."""

    def __init__(self, data_dir: Path | None = None, env_overrides: dict[str, str] | None = None) -> None:
        self._temp: tempfile.TemporaryDirectory[str] | None = None
        if data_dir is None:
            self._temp = tempfile.TemporaryDirectory(prefix="kepmuhely-script-")
            data_dir = Path(self._temp.name)
        self.data_dir = data_dir
        self.port = free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        environment = dict(os.environ)
        environment.pop("KEPMUHELY_FAULT", None)
        environment.pop("KEPMUHELY_ALLOW_FAULTS", None)
        environment.update({"KEPMUHELY_DATA_DIR": str(self.data_dir), "PORT": str(self.port), "KEPMUHELY_LOG_LEVEL": "warning"})
        environment.update(env_overrides or {})
        self.process = subprocess.Popen([sys.executable, "-m", "app.server"], cwd=ROOT, env=environment)

    def start(self) -> "LocalServer":
        wait_for_health(self.base_url, timeout=25)
        return self

    def terminate(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)

    def kill(self) -> None:
        """SIGKILL-szerű leállítás: nincs takarítás, a félbeszakadt feladat a helyén marad."""
        self.process.kill()
        self.process.wait(timeout=10)

    def cleanup(self) -> None:
        self.terminate()
        if self._temp is not None:
            self._temp.cleanup()

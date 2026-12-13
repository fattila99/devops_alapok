"""Konfiguráció környezeti változókból, indulás előtt ellenőrizve.

Egyetlen konfigurációs forrás a környezet: ugyanazok a változók működnek
lokálisan, Compose-ban és Kubernetesben. Titkot a szolgáltatás nem tárol.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from app import __version__
from app.errors import ConfigError

DEFAULT_DATA_DIR = "data"
DEFAULT_MAX_UPLOAD_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_PIXELS = 40_000_000
DEFAULT_MAX_STORAGE_BYTES = 512 * 1024 * 1024
DEFAULT_POLL_SECONDS = 0.5

#: Csak `KEPMUHELY_ALLOW_FAULTS=1` mellett engedélyezett hibamódok. A helyreállítási
#: gyakorlat használja; éles környezetben nem kapcsolható be véletlenül.
ALLOWED_FAULTS = ("fail-once",)


def _integer(env: Mapping[str, str], name: str, default: int, minimum: int, maximum: int) -> int:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name}: egész számot vár, kapott érték: {raw!r}") from exc
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name}: a tartomány {minimum}..{maximum}, kapott érték: {value}")
    return value


def _float(env: Mapping[str, str], name: str, default: float, minimum: float, maximum: float) -> float:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name}: számot vár, kapott érték: {raw!r}") from exc
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name}: a tartomány {minimum}..{maximum}, kapott érték: {value}")
    return value


@dataclass(frozen=True)
class Config:
    """A futtatáshoz szükséges, validált beállítások."""

    data_dir: Path
    host: str
    port: int
    max_upload_bytes: int
    max_pixels: int
    max_storage_bytes: int
    poll_seconds: float
    processing_delay_ms: int
    log_level: str
    version: str
    revision: str
    fault: str = ""

    @property
    def db_path(self) -> Path:
        return self.data_dir / "kepmuhely.sqlite3"

    @property
    def blobs_dir(self) -> Path:
        return self.data_dir / "blobs"

    def ensure_dirs(self) -> "Config":
        try:
            self.blobs_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ConfigError(
                f"KEPMUHELY_DATA_DIR nem hozható létre: {self.data_dir} ({exc.strerror or exc}). "
                "Állíts egy írható könyvtárra, például .lab/dev-data."
            ) from exc
        return self

    def public_dict(self) -> dict[str, object]:
        return {
            "version": self.version,
            "revision": self.revision,
            "max_upload_bytes": self.max_upload_bytes,
            "max_pixels": self.max_pixels,
            "max_storage_bytes": self.max_storage_bytes,
        }

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "Config":
        env = os.environ if environ is None else environ
        data_dir = Path(env.get("KEPMUHELY_DATA_DIR", DEFAULT_DATA_DIR).strip() or DEFAULT_DATA_DIR).expanduser()
        if not data_dir.is_absolute():
            data_dir = (Path.cwd() / data_dir).resolve()
        fault = env.get("KEPMUHELY_FAULT", "").strip().lower()
        allow_faults = env.get("KEPMUHELY_ALLOW_FAULTS", "").strip().lower() in {"1", "true", "yes", "on"}
        if fault and fault not in ALLOWED_FAULTS:
            raise ConfigError(f"KEPMUHELY_FAULT: ismeretlen hibamód: {fault!r}; engedett: {', '.join(ALLOWED_FAULTS)}")
        if fault and not allow_faults:
            raise ConfigError("KEPMUHELY_FAULT csak KEPMUHELY_ALLOW_FAULTS=1 mellett engedélyezett.")
        return cls(
            data_dir=data_dir,
            host=env.get("HOST", "127.0.0.1").strip() or "127.0.0.1",
            port=_integer(env, "PORT", 8080, 1, 65535),
            max_upload_bytes=_integer(env, "KEPMUHELY_MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES, 1024, 64 * 1024 * 1024),
            max_pixels=_integer(env, "KEPMUHELY_MAX_PIXELS", DEFAULT_MAX_PIXELS, 10_000, 200_000_000),
            max_storage_bytes=_integer(
                env, "KEPMUHELY_MAX_STORAGE_BYTES", DEFAULT_MAX_STORAGE_BYTES, 1024 * 1024, 100 * 1024 * 1024 * 1024
            ),
            poll_seconds=_float(env, "KEPMUHELY_POLL_SECONDS", DEFAULT_POLL_SECONDS, 0.05, 30.0),
            processing_delay_ms=_integer(env, "KEPMUHELY_PROCESSING_DELAY_MS", 0, 0, 60_000),
            log_level=env.get("KEPMUHELY_LOG_LEVEL", "info").strip().lower() or "info",
            version=env.get("KEPMUHELY_VERSION", __version__).strip() or __version__,
            revision=env.get("KEPMUHELY_REVISION", "local").strip() or "local",
            fault=fault,
        )

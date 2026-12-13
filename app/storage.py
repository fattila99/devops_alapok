"""SQLite állapotgép és blobtár.

Egy szerverre méretezett megoldás: a feladatok sora maga a `jobs` tábla, a
fájlok a `blobs/<job_id>/` könyvtárban élnek. A két adat együtt mozog: a sor a
metaadat, a blobtár a tartalom. A WAL mód miatt a HTTP-szálak és a feldolgozó
szál párhuzamosan olvashatnak, az írások rövidek.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.config import Config

STATES = ("queued", "processing", "ready", "failed")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('queued', 'processing', 'ready', 'failed')),
    preset TEXT NOT NULL,
    filename TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    width INTEGER,
    height INTEGER,
    original_file TEXT NOT NULL,
    variants TEXT NOT NULL DEFAULT '[]',
    variants_bytes INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_jobs_state ON jobs(state, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS ux_jobs_dedupe ON jobs(sha256, preset) WHERE state <> 'failed';
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Storage:
    def __init__(self, config: Config) -> None:
        self.config = config
        config.ensure_dirs()
        with self.connect() as connection:
            connection.executescript(SCHEMA)

    @property
    def blobs_dir(self) -> Path:
        return self.config.blobs_dir

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.config.db_path, timeout=30.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _job(row: sqlite3.Row) -> dict[str, object]:
        job = dict(row)
        job["variants"] = json.loads(job["variants"] or "[]")
        return job

    # -- olvasás ---------------------------------------------------------

    def get_job(self, job_id: str) -> dict[str, object] | None:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._job(row) if row else None

    def find_duplicate(self, sha256: str, preset: str) -> dict[str, object] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM jobs WHERE sha256 = ? AND preset = ? AND state <> 'failed' ORDER BY created_at LIMIT 1",
                (sha256, preset),
            ).fetchone()
        return self._job(row) if row else None

    def list_jobs(self, state: str | None = None, limit: int = 20, offset: int = 0) -> list[dict[str, object]]:
        with self.connect() as connection:
            if state:
                rows = connection.execute(
                    "SELECT * FROM jobs WHERE state = ? ORDER BY created_at DESC LIMIT ? OFFSET ?", (state, limit, offset)
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ? OFFSET ?", (limit, offset)
                ).fetchall()
        return [self._job(row) for row in rows]

    def counts(self) -> dict[str, int]:
        counts = {state: 0 for state in STATES}
        with self.connect() as connection:
            for row in connection.execute("SELECT state, COUNT(*) AS total FROM jobs GROUP BY state"):
                counts[row["state"]] = row["total"]
        return counts

    def usage_bytes(self) -> int:
        with self.connect() as connection:
            row = connection.execute("SELECT COALESCE(SUM(size + variants_bytes), 0) AS total FROM jobs").fetchone()
        return int(row["total"])

    def queue_age_seconds(self) -> float | None:
        with self.connect() as connection:
            row = connection.execute("SELECT MIN(created_at) AS oldest FROM jobs WHERE state = 'queued'").fetchone()
        if not row or not row["oldest"]:
            return None
        created = datetime.fromisoformat(str(row["oldest"]).replace("Z", "+00:00"))
        return max(0.0, (datetime.now(timezone.utc) - created).total_seconds())

    # -- állapotgép ------------------------------------------------------

    def create_job(
        self,
        *,
        job_id: str,
        preset: str,
        filename: str,
        content_type: str,
        size: int,
        sha256: str,
        width: int,
        height: int,
        original_file: str,
    ) -> dict[str, object]:
        stamp = _now()
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO jobs
                   (id, state, preset, filename, content_type, size, sha256, width, height, original_file,
                    created_at, updated_at)
                   VALUES (?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (job_id, preset, filename, content_type, size, sha256, width, height, original_file, stamp, stamp),
            )
        job = self.get_job(job_id)
        assert job is not None
        return job

    def claim_next(self) -> dict[str, object] | None:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT id FROM jobs WHERE state = 'queued' ORDER BY created_at LIMIT 1").fetchone()
            if row is None:
                connection.execute("COMMIT")
                return None
            stamp = _now()
            connection.execute(
                "UPDATE jobs SET state = 'processing', attempts = attempts + 1, started_at = ?, updated_at = ? WHERE id = ?",
                (stamp, stamp, row["id"]),
            )
            connection.execute("COMMIT")
        return self.get_job(str(row["id"]))

    def complete_job(self, job_id: str, variants: list[dict[str, object]], width: int, height: int) -> bool:
        stamp = _now()
        with self.connect() as connection:
            cursor = connection.execute(
                """UPDATE jobs SET state = 'ready', variants = ?, variants_bytes = ?, width = ?, height = ?,
                   reason = NULL, error = NULL, finished_at = ?, updated_at = ?
                   WHERE id = ? AND state = 'processing'""",
                (
                    json.dumps(variants, ensure_ascii=False),
                    sum(int(item["bytes"]) for item in variants),
                    width,
                    height,
                    stamp,
                    stamp,
                    job_id,
                ),
            )
            return cursor.rowcount == 1

    def fail_job(self, job_id: str, reason: str, message: str) -> bool:
        stamp = _now()
        with self.connect() as connection:
            cursor = connection.execute(
                """UPDATE jobs SET state = 'failed', reason = ?, error = ?, finished_at = ?, updated_at = ?
                   WHERE id = ? AND state = 'processing'""",
                (reason, message, stamp, stamp, job_id),
            )
            return cursor.rowcount == 1

    def requeue_processing(self) -> int:
        """Induláskori helyreállítás: a félbeszakadt feldolgozások visszakerülnek a sorba."""
        stamp = _now()
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE jobs SET state = 'queued', started_at = NULL, updated_at = ? WHERE state = 'processing'", (stamp,)
            )
            return cursor.rowcount

    def retry_job(self, job_id: str) -> dict[str, object] | None:
        stamp = _now()
        with self.connect() as connection:
            connection.execute(
                """UPDATE jobs SET state = 'queued', reason = NULL, error = NULL, started_at = NULL,
                   finished_at = NULL, updated_at = ? WHERE id = ? AND state = 'failed'""",
                (stamp, job_id),
            )
        return self.get_job(job_id)

    def delete_job(self, job_id: str) -> bool:
        with self.connect() as connection:
            cursor = connection.execute("DELETE FROM jobs WHERE id = ? AND state <> 'processing'", (job_id,))
            deleted = cursor.rowcount == 1
        if deleted:
            shutil.rmtree(self.blobs_dir / job_id, ignore_errors=True)
        return deleted

    # -- blobtár ---------------------------------------------------------

    def write_blob(self, job_id: str, filename: str, data: bytes) -> Path:
        directory = self.blobs_dir / job_id
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / filename
        temporary = directory / f".{filename}.tmp"
        temporary.write_bytes(data)
        os.replace(temporary, target)
        return target

    def blob_path(self, job_id: str, filename: str) -> Path:
        directory = self.blobs_dir / job_id
        target = (directory / filename).resolve()
        if target.parent != directory.resolve():
            raise ValueError(f"Érvénytelen blobnév: {filename!r}")
        return target

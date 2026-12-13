"""Az SQLite állapotgép és a blobtár tesztjei."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.storage import Storage
from tests.support import config_for


class StorageCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="kepmuhely-storage-")
        self.directory = Path(self._temp.name)
        self.config = config_for(self.directory)
        self.storage = Storage(self.config)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def create(self, *, sha256: str = "a" * 64, preset: str = "balanced") -> dict[str, object]:
        return self.storage.create_job(
            job_id="f" * 32,
            preset=preset,
            filename="kep.png",
            content_type="image/png",
            size=1000,
            sha256=sha256,
            width=640,
            height=480,
            original_file="original.png",
        )

    def test_letrehozas_es_olvasas(self) -> None:
        job = self.create()
        self.assertEqual(job["state"], "queued")
        self.assertEqual(job["filename"], "kep.png")
        self.assertIsNotNone(self.storage.get_job("f" * 32))
        self.assertIsNone(self.storage.get_job("e" * 32))

    def test_deduplikacio_azonos_sha_es_preset(self) -> None:
        self.create()
        with self.assertRaises(sqlite3.IntegrityError):
            self.create()
        duplicate = self.storage.find_duplicate("a" * 64, "balanced")
        self.assertIsNotNone(duplicate)
        self.assertIsNone(self.storage.find_duplicate("a" * 64, "tiny"))

    def test_sikertelen_feladat_utan_ujra_feltoltheto(self) -> None:
        self.create()
        self.storage.claim_next()
        self.assertTrue(self.storage.fail_job("f" * 32, "corrupt_image", "sérült"))
        new_job = self.storage.create_job(
            job_id="d" * 32,
            preset="balanced",
            filename="kep.png",
            content_type="image/png",
            size=1000,
            sha256="a" * 64,
            width=640,
            height=480,
            original_file="original.png",
        )
        self.assertEqual(new_job["state"], "queued")

    def test_claim_allapotgep(self) -> None:
        self.create()
        job = self.storage.claim_next()
        assert job is not None
        self.assertEqual(job["state"], "processing")
        self.assertEqual(job["attempts"], 1)
        self.assertIsNone(self.storage.claim_next())

    def test_befejezes_es_hasznalat(self) -> None:
        self.create()
        self.storage.claim_next()
        variants = [{"name": "thumb", "bytes": 200}, {"name": "preview", "bytes": 300}, {"name": "full", "bytes": 500}]
        self.assertTrue(self.storage.complete_job("f" * 32, variants, 640, 480))
        job = self.storage.get_job("f" * 32)
        assert job is not None
        self.assertEqual(job["state"], "ready")
        self.assertEqual(len(job["variants"]), 3)
        self.assertEqual(self.storage.usage_bytes(), 1000 + 1000)
        self.assertEqual(self.storage.counts()["ready"], 1)

    def test_meghibasodas_ok_koddal(self) -> None:
        self.create()
        self.storage.claim_next()
        self.assertTrue(self.storage.fail_job("f" * 32, "image_too_large", "túl nagy"))
        job = self.storage.get_job("f" * 32)
        assert job is not None
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["reason"], "image_too_large")
        self.assertEqual(self.storage.counts()["failed"], 1)

    def test_ujrainditas_utan_visszasorolas(self) -> None:
        self.create()
        self.storage.claim_next()
        self.assertEqual(self.storage.requeue_processing(), 1)
        job = self.storage.get_job("f" * 32)
        assert job is not None
        self.assertEqual(job["state"], "queued")
        claimed = self.storage.claim_next()
        assert claimed is not None
        self.assertEqual(claimed["attempts"], 2)

    def test_kezi_ujraprobalas(self) -> None:
        self.create()
        self.storage.claim_next()
        self.storage.fail_job("f" * 32, "injected_process_error", "szándékos")
        retried = self.storage.retry_job("f" * 32)
        assert retried is not None
        self.assertEqual(retried["state"], "queued")
        self.assertIsNone(retried["reason"])
        self.assertEqual(self.storage.counts()["queued"], 1)

    def test_lista_szures_es_hatarok(self) -> None:
        self.create()
        for index in range(3):
            self.storage.create_job(
                job_id=f"{index}" * 32,
                preset="balanced",
                filename=f"{index}.png",
                content_type="image/png",
                size=10,
                sha256=f"{index}" * 64,
                width=10,
                height=10,
                original_file="original.png",
            )
        self.assertEqual(len(self.storage.list_jobs()), 4)
        self.assertEqual(len(self.storage.list_jobs(limit=2)), 2)
        self.assertEqual(len(self.storage.list_jobs(state="queued", limit=3)), 3)

    def test_torles_fajlokkal(self) -> None:
        self.create()
        self.storage.write_blob("f" * 32, "original.png", b"adat")
        self.assertTrue((self.storage.blobs_dir / ("f" * 32) / "original.png").is_file())
        self.assertTrue(self.storage.delete_job("f" * 32))
        self.assertIsNone(self.storage.get_job("f" * 32))
        self.assertFalse((self.storage.blobs_dir / ("f" * 32)).exists())

    def test_blob_utvonal_vedett(self) -> None:
        with self.assertRaises(ValueError):
            self.storage.blob_path("f" * 32, "../kep.png")

    def test_sor_hossza_es_kora(self) -> None:
        self.assertIsNone(self.storage.queue_age_seconds())
        self.create()
        age = self.storage.queue_age_seconds()
        assert age is not None
        self.assertGreaterEqual(age, 0.0)
        self.storage.claim_next()
        self.assertIsNone(self.storage.queue_age_seconds())


if __name__ == "__main__":
    unittest.main()

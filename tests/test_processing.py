"""Képfeldolgozási tesztek valódi Pillow-kódolással."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app.errors import JobError
from app.processing import FORMAT_INFO, inspect, process_file
from tests.support import image_bytes


class InspectContract(unittest.TestCase):
    def test_png_jpeg_webp_felismerese(self) -> None:
        for image_format in ("PNG", "JPEG", "WEBP"):
            detected, mime, width, height = inspect(image_bytes(image_format, (300, 200)))
            self.assertEqual(detected, image_format)
            self.assertEqual(mime, FORMAT_INFO[image_format][1])
            self.assertEqual((width, height), (300, 200))

    def test_veletlen_bajtok_nem_kep(self) -> None:
        with self.assertRaises(JobError) as context:
            inspect(b"ez nem kep, csak szoveg")
        self.assertEqual(context.exception.reason, "unsupported_image")

    def test_csonka_png_serult(self) -> None:
        png = image_bytes("PNG")
        with self.assertRaises(JobError) as context:
            inspect(png[: len(png) // 2])
        self.assertIn(context.exception.reason, {"corrupt_image", "unsupported_image"})

    def test_ures_fajl(self) -> None:
        with self.assertRaises(JobError) as context:
            inspect(b"")
        self.assertEqual(context.exception.reason, "empty_upload")


class ProcessingContract(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="kepmuhely-processing-")
        self.directory = Path(self._temp.name)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def _write(self, data: bytes, name: str = "forras.png") -> Path:
        path = self.directory / name
        path.write_bytes(data)
        return path

    def test_harom_webp_szarmazek_keletkezik(self) -> None:
        source = self._write(image_bytes("PNG", (1600, 900)))
        variants, width, height = process_file(source, "balanced", 40_000_000, "jobid")
        self.assertEqual((width, height), (1600, 900))
        self.assertEqual([variant.name for variant in variants], ["thumb", "preview", "full"])
        for variant in variants:
            self.assertTrue(variant.data.startswith(b"RIFF"))
            self.assertEqual(variant.data[8:12], b"WEBP")
            self.assertEqual(variant.content_type, "image/webp")
            self.assertEqual(variant.filename, f"jobid-{variant.name}.webp")

    def test_elonezet_es_belyegkep_atmeretezve(self) -> None:
        variants, _width, _height = process_file(self._write(image_bytes("PNG", (1600, 900))), "balanced", 40_000_000, "j")
        thumb = next(variant for variant in variants if variant.name == "thumb")
        preview = next(variant for variant in variants if variant.name == "preview")
        full = next(variant for variant in variants if variant.name == "full")
        self.assertLessEqual(max(thumb.width, thumb.height), 320)
        self.assertLessEqual(max(preview.width, preview.height), 1280)
        self.assertEqual((full.width, full.height), (1600, 900))

    def test_aprosag_preset_eros_kompresszio(self) -> None:
        variants, _width, _height = process_file(self._write(image_bytes("PNG", (1600, 900))), "tiny", 40_000_000, "j")
        thumb = next(variant for variant in variants if variant.name == "thumb")
        self.assertLessEqual(max(thumb.width, thumb.height), 200)

    def test_pixel_limit_tullepve_hiba(self) -> None:
        source = self._write(image_bytes("PNG", (500, 500)))
        with self.assertRaises(JobError) as context:
            process_file(source, "balanced", 10_000, "j")
        self.assertEqual(context.exception.reason, "image_too_large")

    def test_atlatszo_png_is_feldolgozhato(self) -> None:
        image = Image.new("RGBA", (400, 300), (10, 20, 30, 128))
        path = self.directory / "alpha.png"
        image.save(path, format="PNG")
        variants, width, height = process_file(path, "balanced", 40_000_000, "j")
        self.assertEqual((width, height), (400, 300))
        self.assertEqual(len(variants), 3)

    def test_jpeg_forras_is_feldolgozhato(self) -> None:
        variants, _width, _height = process_file(self._write(image_bytes("JPEG", (800, 600)), "forras.jpg"), "balanced", 40_000_000, "j")
        self.assertEqual(len(variants), 3)


if __name__ == "__main__":
    unittest.main()

"""Tiszta egységtesztek az üzleti szabályokra (hálózat nélkül)."""

from __future__ import annotations

import unittest

from app.domain import DEFAULT_PRESET, DOWNLOADABLE_VARIANTS, PRESETS, human_bytes, preset, sanitize_filename
from app.errors import ApiError


class PresetContract(unittest.TestCase):
    def test_alap_elobeallitas_harom_szarmazek(self) -> None:
        definition = preset(None)
        self.assertEqual(definition.name, DEFAULT_PRESET)
        self.assertEqual([variant.name for variant in definition.variants], ["thumb", "preview", "full"])

    def test_minden_elobeallitas_letezik(self) -> None:
        for name in PRESETS:
            self.assertEqual(preset(name).name, name)
            self.assertEqual(preset(name.upper()).name, name)

    def test_ismeretlen_elobeallitas_hiba(self) -> None:
        with self.assertRaises(ApiError) as context:
            preset("nagy")
        self.assertEqual(context.exception.status, 400)
        self.assertEqual(context.exception.reason, "unknown_preset")

    def test_letoltheto_valtozatok(self) -> None:
        self.assertIn("original", DOWNLOADABLE_VARIANTS)
        for variant in ("thumb", "preview", "full"):
            self.assertIn(variant, DOWNLOADABLE_VARIANTS)


class FilenameContract(unittest.TestCase):
    def test_utvonal_es_vezerlokarakter_eltavolitva(self) -> None:
        self.assertEqual(sanitize_filename("../../etc/passwd"), "passwd")
        self.assertEqual(sanitize_filename("c:\\temp\\kep.png"), "kep.png")
        self.assertEqual(sanitize_filename("kep\x00.png"), "kep.png")

    def test_ures_nev_helyettesitve(self) -> None:
        self.assertEqual(sanitize_filename("   "), "kep")
        self.assertEqual(sanitize_filename(None), "kep")

    def test_hosszu_nev_roviditve(self) -> None:
        name = "a" * 200 + ".png"
        self.assertLessEqual(len(sanitize_filename(name)), 120)
        self.assertTrue(sanitize_filename(name).endswith(".png"))

    def test_emberi_nev_megmarad(self) -> None:
        self.assertEqual(sanitize_filename("nyaralás 2026.png"), "nyaralás 2026.png")


class FormattingContract(unittest.TestCase):
    def test_bajt_meretek(self) -> None:
        self.assertEqual(human_bytes(0), "0 B")
        self.assertEqual(human_bytes(999), "999 B")
        self.assertEqual(human_bytes(2048), "2.0 KiB")
        self.assertEqual(human_bytes(5 * 1024 * 1024), "5.0 MiB")


if __name__ == "__main__":
    unittest.main()

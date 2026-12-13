"""Üzleti szabályok: előbeállítások, fájlnevek, formázás.

A képformátumot nem a kliens `Content-Type`-ja dönti el: a fájl tartalmát a
`processing` modul ellenőrzi, itt csak a feltöltés metaadatai és a
megjelenítéshez használt segédfüggvények élnek.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping

from app.errors import ApiError

DEFAULT_PRESET = "balanced"

#: Letölthető fájlok: az eredeti + az előbeállítás származékai.
DOWNLOADABLE_VARIANTS: tuple[str, ...] = ("original", "thumb", "preview", "full")


@dataclass(frozen=True)
class VariantSpec:
    """Egy előállítandó WebP származék leírása."""

    name: str
    max_edge: int | None
    quality: int

    def as_dict(self) -> dict[str, object]:
        return {"name": self.name, "max_edge": self.max_edge, "quality": self.quality}


@dataclass(frozen=True)
class Preset:
    """Előbeállítás: méret- és minőségpolitika egy feltöltéshez."""

    name: str
    label: str
    variants: tuple[VariantSpec, ...]

    def as_dict(self) -> dict[str, object]:
        return {"name": self.name, "label": self.label, "variants": [variant.as_dict() for variant in self.variants]}


PRESETS: Mapping[str, Preset] = {
    "balanced": Preset(
        "balanced",
        "Kiegyensúlyozott",
        (
            VariantSpec("thumb", 320, 72),
            VariantSpec("preview", 1280, 78),
            VariantSpec("full", None, 82),
        ),
    ),
    "tiny": Preset(
        "tiny",
        "Apró (erős tömörítés)",
        (
            VariantSpec("thumb", 200, 60),
            VariantSpec("preview", 900, 68),
            VariantSpec("full", None, 55),
        ),
    ),
}

_UNSAFE_FILENAME = re.compile(r"[\x00-\x1f\x7f/\\]")


def preset(name: str | None) -> Preset:
    """A kért előbeállítás; ismeretlen név 400-as hibát ad."""
    if not name or not name.strip():
        return PRESETS[DEFAULT_PRESET]
    key = name.strip().lower()
    if key not in PRESETS:
        raise ApiError(400, "unknown_preset", f"Ismeretlen előbeállítás: {name!r}. Elérhető: {', '.join(sorted(PRESETS))}.")
    return PRESETS[key]


def sanitize_filename(raw: str | None, fallback: str = "kep") -> str:
    """Megőrzi az emberi nevet, de eltávolítja az útvonal- és vezérlőkaraktereket."""
    name = (raw or "").strip().replace("\\", "/")
    name = name.rsplit("/", 1)[-1]
    name = _UNSAFE_FILENAME.sub("", name).strip(" .")
    if not name:
        return fallback
    if len(name) > 120:
        stem, dot, extension = name.rpartition(".")
        name = stem[: 119 - len(extension)] + "." + extension if dot and len(extension) <= 10 else name[:120]
    return name


def human_bytes(value: int | float) -> str:
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if abs(amount) < 1024.0:
            return f"{int(amount)} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024.0
    return f"{amount:.1f} TiB"

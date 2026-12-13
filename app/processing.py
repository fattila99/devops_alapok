"""Képfeldolgozás Pillow-val: bélyegkép, előnézet és teljes méretű WebP.

A feldolgozás a HTTP API háttérszálán fut, ezért a feltöltés gyors marad, a
CPU-igényes dekódolás pedig nem blokkolja a kiszolgálást. Minden hiba `JobError`,
gépi ok-kóddal; a döntés (sikeres / sikertelen) a `storage` állapotgépébe kerül.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from app.domain import Preset, preset
from app.errors import JobError

Image.MAX_IMAGE_PIXELS = None  # a saját pixel-limitünket használjuk

#: Pillow-formátum -> (kiterjesztés, MIME). Csak ezt a hármat fogadjuk el.
FORMAT_INFO = {
    "JPEG": ("jpg", "image/jpeg"),
    "PNG": ("png", "image/png"),
    "WEBP": ("webp", "image/webp"),
}
WEBP_METHOD = 6  # 0-6: legjobb tömörítés, cserébe lassabb – ez a háttérszál CPU-ja


@dataclass(frozen=True)
class Variant:
    """Egy elkészült származék; a bájtok a memóriában utaznak a blobtárig."""

    name: str
    filename: str
    content_type: str
    bytes: int
    width: int
    height: int
    data: bytes

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "filename": self.filename,
            "content_type": self.content_type,
            "bytes": self.bytes,
            "width": self.width,
            "height": self.height,
        }


def _open_error(exc: Exception) -> JobError:
    if isinstance(exc, UnidentifiedImageError):
        return JobError("unsupported_image", "A fájl nem ismerhető fel képként.")
    return JobError("corrupt_image", "A képfájl sérült vagy csonka.")


def inspect(data: bytes) -> tuple[str, str, int, int]:
    """Feltöltéskori ellenőrzés: (formátum, MIME, szélesség, magasság)."""
    if not data:
        raise JobError("empty_upload", "Üres fájl nem tölthető fel.")
    try:
        with Image.open(io.BytesIO(data)) as image:
            detected = (image.format or "").upper()
            width, height = image.size
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise _open_error(exc) from exc
    if detected not in FORMAT_INFO:
        raise JobError("unsupported_image", f"A képformátum ({detected or 'ismeretlen'}) nem támogatott.")
    if width <= 0 or height <= 0:
        raise JobError("empty_image", "Üres kép.")
    return detected, FORMAT_INFO[detected][1], width, height


def _normalize(image: Image.Image) -> Image.Image:
    """Minden képből RGB vagy RGBA lesz, hogy a WebP-kódoló egyformán kezelje."""
    if image.mode in {"RGB", "RGBA"}:
        return image
    if image.mode in {"P", "PA", "LA"} or "transparency" in image.info:
        return image.convert("RGBA")
    return image.convert("RGB")


def _encode(base: Image.Image, name: str, max_edge: int | None, quality: int, job_id: str) -> Variant:
    frame = base.copy()
    if max_edge is not None and max(frame.size) > max_edge:
        frame.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    frame.save(buffer, format="WEBP", quality=quality, method=WEBP_METHOD)
    data = buffer.getvalue()
    width, height = frame.size
    return Variant(
        name=name,
        filename=f"{job_id}-{name}.webp",
        content_type="image/webp",
        bytes=len(data),
        width=width,
        height=height,
        data=data,
    )


def process_file(source: Path, preset_name: str, max_pixels: int, job_id: str) -> tuple[list[Variant], int, int]:
    """A forrásfájlból előállítja az előbeállítás származékait.

    Visszatérés: (származékok, eredeti szélesség, eredeti magasság).
    """
    definition: Preset = preset(preset_name)
    try:
        with Image.open(source) as probe:
            detected = (probe.format or "").upper()
            width, height = probe.size
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise _open_error(exc) from exc
    if detected not in FORMAT_INFO:
        raise JobError("unsupported_image", f"A képformátum ({detected or 'ismeretlen'}) nem támogatott.")
    if width * height > max_pixels:
        raise JobError("image_too_large", f"A kép {width}×{height} mérete meghaladja a {max_pixels} pixeles limitet.")
    try:
        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened)
            image.load()
            base = _normalize(image)
            variants = [_encode(base, spec.name, spec.max_edge, spec.quality, job_id) for spec in definition.variants]
    except MemoryError as exc:
        raise JobError("out_of_memory", "A kép feldolgozásához nem volt elég memória.", retryable=True) from exc
    except (OSError, SyntaxError) as exc:
        raise _open_error(exc) from exc
    return variants, width, height

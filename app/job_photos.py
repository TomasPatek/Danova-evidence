"""Photos of a job (zakázka) taken on site: ``zakazky-fotky.csv`` + JPEG files.

Every upload is decoded and saved again: turned upright by its EXIF orientation, scaled
down, re-encoded as JPEG and stripped of all metadata (GPS position, camera, time). The
original file is never stored. Files live in ``zakazky/<id zakázky>/`` in the data folder,
next to ``zakazky.csv``, so the nightly backup takes them along.
"""

from __future__ import annotations

import io
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

from app.jobs import ZAKAZKY_SCHEMA
from app.storage import Column, ColumnKind, Record, Storage, TableSchema
from app.storage.atomic import atomic_write_bytes

PHOTO_DIR = "zakazky"
MAX_SIDE = 2000  # long side of the stored photo, px
THUMB_SIDE = 400  # long side of the thumbnail in the gallery, px
JPEG_QUALITY = 85
THUMB_QUALITY = 80
# Same ceiling as the reading of received documents (app/ingest/qr.py): a 48 Mpx phone photo
# passes, a crafted "decompression bomb" is refused before any pixel is decoded.
MAX_PIXELS = 60_000_000
MAX_CAPTION = 200
MAX_FILES = 20

FOTKY_SCHEMA = TableSchema(
    name="zakazky-fotky.csv",
    description=(
        "Fotky k zakázkám. Soubory jsou ve složce `zakazky/<id zakázky>/` vedle tohoto "
        "souboru: `<id>.jpg` (zmenšená fotka bez údajů EXIF, tedy i bez polohy) "
        "a `<id>-nahled.jpg` (náhled do galerie)."
    ),
    columns=(
        Column("id", description="Neměnný identifikátor `FNNNN`, např. `F0001`."),
        Column("zakazka_id", description="Zakázka, odkaz na `zakazky.csv`."),
        Column(
            "soubor",
            description="Cesta k fotce v `/data`, např. `zakazky/Z2026-001/F0001.jpg`.",
        ),
        Column("popisek", description="Popisek fotky; může být prázdný."),
        Column("pridano", ColumnKind.DATETIME, "Kdy byla fotka nahrána."),
        Column("puvodni_nazev", description="Název souboru z telefonu nebo počítače."),
    ),
)

_PHOTO_ID_RE = re.compile(r"^F(\d{4,})$")
_JOB_ID_RE = re.compile(r"^Z\d{4}-\d{3,}$")
_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"avif"}


class PhotoError(ValueError):
    """The photo is not accepted (Czech message)."""


def _format_of(data: bytes) -> str:
    """Pillow format name from the content; never trust the file name or the browser."""
    if not data:
        raise PhotoError("Soubor je prázdný.")
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    if data[4:8] == b"ftyp" and data[8:12] in _HEIF_BRANDS:
        raise PhotoError(
            "Fotka je ve formátu HEIC, který aplikace neumí přečíst. Nahrajte ji přímo "
            "z aplikace v Safari (iPhone ji při nahrání sám převede na JPEG), nebo "
            "v iPhonu zvolte Nastavení → Fotoaparát → Formáty → Nejkompatibilnější."
        )
    raise PhotoError("Nepodporovaný typ souboru. Nahrajte fotku ve formátu JPEG, PNG nebo WebP.")


def _flatten(image: Image.Image) -> Image.Image:
    """RGB without transparency (a transparent PNG gets a white background)."""
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


def _jpeg(image: Image.Image, quality: int) -> bytes:
    # A fresh image carries no metadata at all: EXIF (GPS), XMP, ICC and comments stay behind.
    clean = Image.new("RGB", image.size)
    clean.paste(image)
    buf = io.BytesIO()
    clean.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def process_photo(data: bytes) -> tuple[bytes, bytes]:
    """Validated upload -> (photo, thumbnail), both JPEG without metadata."""
    fmt = _format_of(data)
    try:
        with Image.open(io.BytesIO(data), formats=[fmt]) as source:
            width, height = source.size
            if width < 1 or height < 1 or width * height > MAX_PIXELS:
                raise PhotoError("Fotka má příliš velké rozlišení. Nahrajte menší fotku.")
            # JPEG can decode straight at a smaller scale: fast and light on memory.
            source.draft("RGB", (MAX_SIDE, MAX_SIDE))
            image = ImageOps.exif_transpose(source)
            image = _flatten(image)
    except PhotoError:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise PhotoError("Fotku se nepodařilo přečíst. Soubor je poškozený.") from exc
    image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    photo = _jpeg(image, JPEG_QUALITY)
    thumb = image.copy()
    thumb.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.Resampling.LANCZOS)
    return photo, _jpeg(thumb, THUMB_QUALITY)


def clean_caption(text: str) -> str:
    text = " ".join(text.split())
    return text[:MAX_CAPTION]


def clean_filename(name: str) -> str:
    """Just the base name, printable, short (it is only shown, never used as a path)."""
    base = re.split(r"[\\/]", name or "")[-1]
    base = "".join(ch for ch in base if unicodedata.category(ch)[0] != "C")
    return base.strip()[:120]


class JobPhotos:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage
        self.table = storage.table(FOTKY_SCHEMA)

    def for_job(self, job_id: str) -> list[Record]:
        rows = [r for r in self.table.all() if r["zakazka_id"] == job_id]
        rows.sort(key=lambda r: _seq(r["id"]))
        return rows

    def get(self, job_id: str, photo_id: str) -> Record | None:
        """The photo, only if it belongs to the job (ids from the URL are never trusted)."""
        if not _PHOTO_ID_RE.match(photo_id):
            return None
        row = self.table.get(photo_id)
        if row is None or row["zakazka_id"] != job_id:
            return None
        return row

    def _dir(self, job_id: str) -> Path:
        return self.storage.data_dir / PHOTO_DIR / job_id

    def path(self, photo: Record, thumbnail: bool = False) -> Path | None:
        """File of the photo; never anything outside the job's photo folder."""
        job_id, photo_id = photo["zakazka_id"], photo["id"]
        if not _JOB_ID_RE.match(job_id) or not _PHOTO_ID_RE.match(photo_id):
            return None
        base = self._dir(job_id).resolve()
        name = f"{photo_id}-nahled.jpg" if thumbnail else f"{photo_id}.jpg"
        path = (base / name).resolve()
        if path.parent != base:
            return None
        return path if path.is_file() else None

    def thumbnail(self, photo: Record) -> Path | None:
        """The thumbnail, made again from the photo when it is missing (older restore)."""
        path = self.path(photo, thumbnail=True)
        if path is not None:
            return path
        full = self.path(photo)
        if full is None:
            return None
        try:
            _, thumb = process_photo(full.read_bytes())
        except PhotoError:
            return None
        target = full.with_name(f"{photo['id']}-nahled.jpg")
        atomic_write_bytes(target, thumb)
        return target

    def add(
        self,
        job_id: str,
        data: bytes,
        filename: str = "",
        caption: str = "",
        now: datetime | None = None,
    ) -> Record:
        if self.storage.table(ZAKAZKY_SCHEMA).get(job_id) is None or not _JOB_ID_RE.match(job_id):
            raise PhotoError("Zakázka neexistuje.")
        photo, thumb = process_photo(data)
        added = (now or datetime.now().astimezone()).replace(microsecond=0)

        def build(rows: list[Record]) -> Record:
            # Ids of deleted photos are not handed out again (the audit log remembers them).
            used = {r["id"] for r in rows} | self.storage.audit.created_ids(FOTKY_SCHEMA.name)
            photo_id = f"F{max((_seq(i) for i in used), default=0) + 1:04d}"
            return {
                "id": photo_id,
                "zakazka_id": job_id,
                "soubor": f"{PHOTO_DIR}/{job_id}/{photo_id}.jpg",
                "popisek": clean_caption(caption),
                "pridano": added,
                "puvodni_nazev": clean_filename(filename),
            }

        record = self.table.insert(build)
        folder = self._dir(job_id)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(folder / f"{record['id']}.jpg", photo)
            atomic_write_bytes(folder / f"{record['id']}-nahled.jpg", thumb)
        except OSError:
            self._remove_files(record)
            self.table.delete(record["id"])
            raise
        return record

    def set_caption(self, photo: Record, caption: str) -> Record:
        return self.table.update(photo["id"], {"popisek": clean_caption(caption)})

    def delete(self, photo: Record) -> None:
        self.table.delete(photo["id"])
        self._remove_files(photo)

    def _remove_files(self, photo: Record) -> None:
        for thumbnail in (False, True):
            path = self.path(photo, thumbnail=thumbnail)
            if path is not None:
                path.unlink(missing_ok=True)


def _seq(photo_id: str) -> int:
    m = _PHOTO_ID_RE.match(photo_id)
    return int(m.group(1)) if m else 0

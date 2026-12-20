"""Photos of a job: decoding, EXIF orientation and stripping, limits, storage, safe paths."""

from __future__ import annotations

import io
from datetime import date, datetime
from pathlib import Path

import pytest
from PIL import Image

from app.backup import Backup
from app.config import Settings
from app.job_photos import (
    FOTKY_SCHEMA,
    MAX_SIDE,
    THUMB_SIDE,
    JobPhotos,
    PhotoError,
    process_photo,
)
from app.jobs import ZAKAZKY_SCHEMA
from app.storage import Storage
from tests.unit.test_backup import FakeRestic

ORIENTATION = 0x0112
GPS_IFD = 0x8825


def jpeg(size: tuple[int, int] = (3000, 2000), orientation: int | None = None) -> bytes:
    image = Image.new("RGB", size, "white")
    image.paste((200, 0, 0), (0, 0, size[0] // 2, size[1]))  # left half red
    exif = Image.Exif()
    exif[0x010F] = "Fotoaparát s.r.o."  # Make
    exif[GPS_IFD] = {1: "N", 2: (50.0, 5.0, 0.0), 3: "E", 4: (14.0, 25.0, 0.0)}
    if orientation is not None:
        exif[ORIENTATION] = orientation
    buf = io.BytesIO()
    image.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def encode(image: Image.Image, fmt: str) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format=fmt)
    return buf.getvalue()


def test_photo_is_scaled_and_stripped_of_exif() -> None:
    photo, thumb = process_photo(jpeg())
    with Image.open(io.BytesIO(photo)) as img:
        assert img.format == "JPEG"
        assert max(img.size) == MAX_SIDE
        assert img.size == (2000, 1333)
        assert not img.getexif()
        assert "exif" not in img.info and "icc_profile" not in img.info
    assert b"GPS" not in photo and "Fotoaparát".encode() not in photo
    with Image.open(io.BytesIO(thumb)) as img:
        assert max(img.size) == THUMB_SIDE
        assert not img.getexif()


def test_exif_orientation_is_applied() -> None:
    # Orientation 6: the camera held upright, the pixels stored lying on the side.
    photo, _ = process_photo(jpeg((1200, 800), orientation=6))
    with Image.open(io.BytesIO(photo)) as img:
        assert img.size == (800, 1200)
        # The red left half is now on top.
        r, g, _b = img.convert("RGB").getpixel((400, 100))  # type: ignore[misc]
        assert r > 150 and g < 80


def test_small_photo_is_not_enlarged() -> None:
    photo, _ = process_photo(jpeg((640, 480)))
    with Image.open(io.BytesIO(photo)) as img:
        assert img.size == (640, 480)


@pytest.mark.parametrize("fmt", ["PNG", "WEBP"])
def test_png_and_webp_are_converted_to_jpeg(fmt: str) -> None:
    image = Image.new("RGBA", (300, 200), (0, 0, 0, 0))  # fully transparent
    photo, _ = process_photo(encode(image, fmt))
    with Image.open(io.BytesIO(photo)) as img:
        assert img.format == "JPEG" and img.mode == "RGB"
        assert img.getpixel((10, 10)) == (255, 255, 255)  # type: ignore[comparison-overlap]


def test_heic_is_refused_with_advice() -> None:
    heic = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 64
    with pytest.raises(PhotoError, match=r"HEIC.*Nejkompatibilnější"):
        process_photo(heic)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "prázdný"),
        (b"%PDF-1.7\n", "JPEG, PNG nebo WebP"),
        (b"GIF89a" + b"\x00" * 20, "JPEG, PNG nebo WebP"),
        (b"\xff\xd8\xff\xe0" + b"\x00" * 40, "poškozený"),
    ],
)
def test_other_files_are_refused(data: bytes, message: str) -> None:
    with pytest.raises(PhotoError, match=message):
        process_photo(data)


@pytest.mark.filterwarnings("ignore::PIL.Image.DecompressionBombWarning")
def test_decompression_bomb_is_refused_before_decoding() -> None:
    # 8000 x 8000 = 64 Mpx: tiny as a file, 192 MB once decoded.
    bomb = encode(Image.new("1", (8000, 8000)), "PNG")
    assert len(bomb) < 100_000
    with pytest.raises(PhotoError, match="rozlišení"):
        process_photo(bomb)


# -- storage ------------------------------------------------------------------------


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    s = Storage(tmp_path / "data")
    s.ensure_layout()
    for jid in ("Z2026-001", "Z2026-002"):
        s.table(ZAKAZKY_SCHEMA).insert(
            {
                "id": jid,
                "kontakt_id": "K0001",
                "nazev": "Oprava střechy",
                "adresa_realizace": "",
                "stav": "rozpracováno",
                "datum_zalozeni": date(2026, 1, 5),
                "datum_dokonceni": None,
                "poznamka": "",
                "stav_prace": "rozpracováno",
            }
        )
    return s


def test_add_caption_and_delete(storage: Storage) -> None:
    photos = JobPhotos(storage)
    when = datetime(2026, 12, 20, 9, 30).astimezone()
    first = photos.add("Z2026-001", jpeg(), "C:\\fotky\\IMG_0001.JPG", "  Střecha   před  ", when)
    assert first["id"] == "F0001"
    assert first["soubor"] == "zakazky/Z2026-001/F0001.jpg"
    assert first["popisek"] == "Střecha před"
    assert first["puvodni_nazev"] == "IMG_0001.JPG"
    assert first["pridano"] == when.replace(microsecond=0)
    folder = storage.data_dir / "zakazky" / "Z2026-001"
    assert (folder / "F0001.jpg").is_file() and (folder / "F0001-nahled.jpg").is_file()
    second = photos.add("Z2026-001", jpeg((500, 400)))
    assert [p["id"] for p in photos.for_job("Z2026-001")] == ["F0001", "F0002"]

    photos.set_caption(first, "Střecha po opravě")
    assert storage.table(FOTKY_SCHEMA).get("F0001")["popisek"] == "Střecha po opravě"  # type: ignore[index]

    photos.delete(second)
    assert not (folder / "F0002.jpg").exists() and not (folder / "F0002-nahled.jpg").exists()
    # The id of a deleted photo is never handed out again.
    assert photos.add("Z2026-002", jpeg((500, 400)))["id"] == "F0003"
    # Every change is in the audit log.
    logged = {
        (e["zaznam_id"], e["akce"])
        for e in storage.audit.entries()
        if e["soubor"] == "zakazky-fotky.csv"
    }
    assert {("F0001", "vytvoření"), ("F0001", "změna"), ("F0002", "smazání")} <= logged


def test_refused_photo_leaves_nothing_behind(storage: Storage) -> None:
    photos = JobPhotos(storage)
    with pytest.raises(PhotoError):
        photos.add("Z2026-001", b"%PDF-1.7")
    with pytest.raises(PhotoError, match="Zakázka neexistuje"):
        photos.add("Z2026-999", jpeg())
    assert storage.table(FOTKY_SCHEMA).all() == []
    assert not (storage.data_dir / "zakazky").exists()


def test_photo_belongs_to_its_job_and_paths_stay_inside(storage: Storage) -> None:
    photos = JobPhotos(storage)
    photo = photos.add("Z2026-001", jpeg((500, 400)))
    assert photos.get("Z2026-001", "F0001") is not None
    assert photos.get("Z2026-002", "F0001") is None
    for bad in ("../F0001", "F0001/../../x", "F1", "f0001", ""):
        assert photos.get("Z2026-001", bad) is None
    assert photos.path({**photo, "zakazka_id": "../../etc"}) is None
    assert photos.path({**photo, "id": "../F0001"}) is None
    assert photos.path(photo) == (storage.data_dir / "zakazky" / "Z2026-001" / "F0001.jpg")


def test_missing_thumbnail_is_made_again(storage: Storage) -> None:
    photos = JobPhotos(storage)
    photo = photos.add("Z2026-001", jpeg())
    thumb = storage.data_dir / "zakazky" / "Z2026-001" / "F0001-nahled.jpg"
    thumb.unlink()
    assert photos.thumbnail(photo) == thumb
    with Image.open(thumb) as img:
        assert max(img.size) == THUMB_SIDE


def test_photos_are_in_the_backup(tmp_path: Path) -> None:
    """restic backs up the whole data folder; only the cache and lock files are left out."""
    settings = Settings(
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "config",
        secret_key="k",
        backup_repository=str(tmp_path / "repo"),
        restic_password="heslo-zalohy",
    )
    photo = settings.data_dir / "zakazky" / "Z2026-001" / "F0001.jpg"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"jpeg")
    fake = FakeRestic()
    assert Backup(settings, fake).backup().ok
    args = fake.calls[1][0]
    assert args[1] == "backup" and str(settings.data_dir) in args
    excluded = [args[i + 1] for i, a in enumerate(args) if a == "--exclude"]
    assert excluded == ["*.lock", str(settings.data_dir / ".cache")]
    assert not photo.is_relative_to(settings.data_dir / ".cache")

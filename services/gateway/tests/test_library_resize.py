"""What is stored for an uploaded picture (app/library_images.py), and that the upload route uses it.

Every picture is made here in code.
"""

import io
import struct
import uuid
import zlib

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

from app import library
from app.db.base import get_db
from app.db.library import LibraryFile
from app.db.models import User as DbUser
from app.library_images import prepare_picture
from app.main import app
from app.media_storage import LocalDiskMediaStorage
from app.tokens import issue_token

TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
ORIENTATION, GPS_IFD = 0x0112, 0x8825


def _bytes(image: Image.Image, image_format: str, **options) -> bytes:
    out = io.BytesIO()
    image.save(out, image_format, **options)
    return out.getvalue()


def _open(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def _exif(orientation: int | None = None, gps: bool = False) -> Image.Exif:
    exif = Image.Exif()
    if orientation:
        exif[ORIENTATION] = orientation
    if gps:
        exif[GPS_IFD] = {1: "N", 2: (17.0, 23.0, 0.0), 3: "E", 4: (78.0, 29.0, 0.0)}
    return exif


def _halves(width: int, height: int) -> Image.Image:
    """Red on the left, blue on the right: shows which way up a picture ended."""
    image = Image.new("RGB", (width, height), (0, 0, 255))
    image.paste((255, 0, 0), (0, 0, width // 2, height))
    return image


def _refused(data: bytes, content_type: str) -> int:
    with pytest.raises(HTTPException) as caught:
        prepare_picture(data, content_type)
    return caught.value.status_code


@pytest.mark.parametrize("image_format", TYPES)
def test_a_big_picture_shrinks_and_stays_valid(image_format) -> None:
    data = _bytes(Image.new("RGB", (3200, 1200), "green"), image_format)
    stored = _open(prepare_picture(data, TYPES[image_format]))
    assert (stored.format, stored.size) == (image_format, (1600, 600))


@pytest.mark.parametrize("image_format", TYPES)
def test_a_clean_small_picture_is_kept_byte_for_byte(image_format) -> None:
    data = _bytes(Image.new("RGB", (1600, 900), "green"), image_format)
    assert prepare_picture(data, TYPES[image_format]) == data


@pytest.mark.parametrize("image_format", TYPES)
def test_gps_exif_is_removed_from_a_small_picture(image_format) -> None:
    data = _bytes(Image.new("RGB", (40, 30), "green"), image_format, exif=_exif(gps=True))
    assert _open(data).getexif().get_ifd(GPS_IFD), "the test picture has no GPS to remove"
    stored = _open(prepare_picture(data, TYPES[image_format]))
    assert (stored.format, stored.size) == (image_format, (40, 30))
    assert dict(stored.getexif()) == {} and "exif" not in stored.info


def test_a_comment_png_text_and_trailing_bytes_are_removed() -> None:
    jpeg = _bytes(Image.new("RGB", (8, 8)), "JPEG", comment=b"taken at home")
    assert b"taken at home" not in prepare_picture(jpeg, "image/jpeg")
    text = PngImagePlugin.PngInfo()
    text.add_text("Location", "taken at home")
    png = _bytes(Image.new("RGB", (8, 8)), "PNG", pnginfo=text)
    assert b"taken at home" not in prepare_picture(png, "image/png")
    trailing = _bytes(Image.new("RGB", (8, 8)), "JPEG") + b"taken at home"
    assert b"taken at home" not in prepare_picture(trailing, "image/jpeg")


@pytest.mark.parametrize(("size", "expected"), [((40, 20), (20, 40)), ((3200, 1600), (800, 1600))])
def test_a_rotated_picture_comes_out_upright(size, expected) -> None:
    # Orientation 6: the camera was turned, so the stored left edge is the top.
    data = _bytes(_halves(*size), "JPEG", exif=_exif(orientation=6))
    stored = _open(prepare_picture(data, "image/jpeg"))
    assert stored.size == expected
    assert ORIENTATION not in stored.getexif()
    middle = stored.width // 2
    top = stored.getpixel((middle, stored.height // 4))
    bottom = stored.getpixel((middle, stored.height * 3 // 4))
    assert top[0] > 200 > top[2] and bottom[2] > 200 > bottom[0]


@pytest.mark.parametrize("image_format", ["PNG", "WEBP"])
def test_transparency_survives_a_resize(image_format) -> None:
    image = Image.new("RGBA", (3200, 800), (255, 0, 0, 0))
    image.paste((255, 0, 0, 255), (1600, 0, 3200, 800))
    stored = _open(prepare_picture(_bytes(image, image_format), TYPES[image_format]))
    assert (stored.mode, stored.size) == ("RGBA", (1600, 400))
    assert (stored.getpixel((100, 200))[3], stored.getpixel((1500, 200))[3]) == (0, 255)


def test_a_see_through_palette_png_stays_see_through() -> None:
    image = Image.new("P", (3200, 800), 0)
    image.putpalette([255, 0, 0, 0, 0, 255])
    image.paste(1, (1600, 0, 3200, 800))
    stored = _open(prepare_picture(_bytes(image, "PNG", transparency=0), "image/png"))
    rgba = stored.convert("RGBA")
    assert (rgba.getpixel((100, 200))[3], rgba.getpixel((1500, 200))[3]) == (0, 255)


def test_an_mpo_jpeg_is_stored_as_one_plain_jpeg() -> None:
    data = _bytes(
        Image.new("RGB", (60, 40), "green"),
        "MPO",
        save_all=True,
        append_images=[Image.new("RGB", (60, 40), "red")],
    )
    assert _open(data).format == "MPO"
    stored = _open(prepare_picture(data, "image/jpeg"))
    assert (stored.format, stored.size) == ("JPEG", (60, 40))
    assert getattr(stored, "n_frames", 1) == 1 and "mpinfo" not in stored.info


@pytest.mark.parametrize(
    "data",
    [b"\xff\xd8\xff\xe0 not a picture", _bytes(Image.new("RGB", (400, 400)), "JPEG")[:400]],
    ids=["not a picture", "cut off"],
)
def test_a_corrupt_picture_is_422(data) -> None:
    assert _refused(data, "image/jpeg") == 422


def _png_claiming(width: int, height: int) -> bytes:
    """A tiny PNG whose header says it is huge."""

    def chunk(name: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00"))
        + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize(
    ("width", "height"),
    [(8000, 5001), (20_000, 20_000)],
    ids=["just over", "far over"],
)
def test_over_forty_megapixels_is_422(width, height) -> None:
    assert _refused(_png_claiming(width, height), "image/png") == 422


@pytest.fixture
def upload(db_session, tmp_path, monkeypatch):
    """Send a file as an admin; answers the response and the bytes that were stored."""
    storage = LocalDiskMediaStorage(str(tmp_path))
    monkeypatch.setattr(library, "get_media_storage", lambda: storage)
    app.dependency_overrides[get_db] = lambda: db_session
    admin = DbUser(name="admin", preferred_language="hi", role="admin")
    db_session.add(admin)
    db_session.commit()
    try:
        with TestClient(app) as client:

            def send(data: bytes, content_type: str):
                headers = {
                    "Authorization": f"Bearer {issue_token(admin.id)}",
                    "Content-Type": content_type,
                }
                made = client.post("/admin/library/media", content=data, headers=headers)
                if made.status_code != 201:
                    return made, None
                key = uuid.UUID(made.json()["media_ref"].removeprefix("library:"))
                row = db_session.get(LibraryFile, key)
                stored = storage.get(row.storage_key)
                assert (row.content_type, row.size_bytes) == (content_type, len(stored))
                return made, stored

            yield send
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_the_route_stores_the_shrunk_copy(upload) -> None:
    data = _bytes(Image.new("RGB", (2400, 2400), "green"), "JPEG")
    made, stored = upload(data, "image/jpeg")
    assert made.status_code == 201, made.text
    assert _open(stored).size == (1600, 1600)


def test_the_route_refuses_a_corrupt_picture_and_stores_nothing(upload, tmp_path) -> None:
    made, _ = upload(b"\x89PNG\r\n\x1a\nxx", "image/png")
    assert made.status_code == 422
    assert list(tmp_path.iterdir()) == []


def test_the_route_leaves_audio_as_it_is(upload) -> None:
    data = b"ID3\x04\x00" + bytes(range(256)) * 20
    made, stored = upload(data, "audio/mpeg")
    assert made.status_code == 201, made.text
    assert stored == data

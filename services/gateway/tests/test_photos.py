"""Profile photos, the parts that need no database (app/photos.py): what an upload is turned into, and
the signed link a photo is fetched with.

What must hold, each a test below:
- an upload is accepted by what Pillow DECODES (JPEG, PNG or WebP), never by a file name or a
  Content-Type; anything else, a truncated file, or an image over 40 megapixels is a 422, never a 500,
  and the too-large one is refused before its pixels are decoded;
- what comes out is always a new 512x512 JPEG with no metadata (no GPS, no camera, no rotation tag),
  turned upright from the rotation tag BEFORE that tag is dropped;
- the link is an HMAC with its own "photo:" prefix, lasts between 24 and 48 hours, and is the SAME link
  all day so a browser can keep the picture.
The stored-file side (replace, remove, retention) is tests/test_photo_storage.py.
"""

import hashlib
import hmac
import io
import re
from datetime import UTC, datetime, timedelta

import pytest
from contracts.chat.people import PHOTO_LINK_MAX_AGE
from fastapi import HTTPException
from PIL import ExifTags, Image

from app import photos


def _encode(img: Image.Image, fmt: str, **kwargs) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


def _dominant(pixel) -> str:
    r, g, b = pixel[:3]
    return max((("red", r), ("green", g), ("blue", b)), key=lambda p: p[1])[0]


def _out(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(photos.process(data)))
    img.load()
    return img


# --- what an upload becomes ---------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_jpeg_png_and_webp_come_out_as_a_512_square_jpeg(fmt):
    data = _encode(Image.new("RGB", (300, 200), (200, 30, 30)), fmt)
    img = _out(data)
    assert img.format == "JPEG" and img.size == (512, 512) and img.mode == "RGB"
    assert _dominant(img.getpixel((256, 256))) == "red"


def test_a_photo_with_gps_and_a_rotation_tag_comes_out_upright_with_no_exif():
    # An upright portrait, red on top and blue below...
    upright = Image.new("RGB", (100, 200), (0, 0, 255))
    upright.paste((255, 0, 0), (0, 0, 100, 100))
    # ...stored the way a phone does it: pixels turned sideways, plus an Orientation tag (6 = "turn
    # 90 degrees clockwise to display") and a GPS position.
    sideways = upright.rotate(90, expand=True)
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    exif[ExifTags.Base.Make] = "SomePhone"
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps[ExifTags.GPS.GPSLatitudeRef] = "N"
    gps[ExifTags.GPS.GPSLatitude] = (12.0, 58.0, 30.0)
    gps[ExifTags.GPS.GPSLongitudeRef] = "E"
    gps[ExifTags.GPS.GPSLongitude] = (77.0, 35.0, 10.0)
    data = _encode(sideways, "JPEG", exif=exif)

    # The test means something only if the input really carries what we say it does.
    before = Image.open(io.BytesIO(data)).getexif()
    assert before.get(ExifTags.Base.Orientation) == 6
    assert before.get_ifd(ExifTags.IFD.GPSInfo).get(ExifTags.GPS.GPSLatitudeRef) == "N"

    raw = photos.process(data)
    img = Image.open(io.BytesIO(raw))
    img.load()
    assert _dominant(img.getpixel((256, 40))) == "red", "the top of the person must be on top"
    assert _dominant(img.getpixel((256, 470))) == "blue"
    assert len(img.getexif()) == 0
    assert "exif" not in img.info and "icc_profile" not in img.info
    assert b"Exif" not in raw[:64] and b"SomePhone" not in raw and b"GPS" not in raw


def test_the_crop_is_a_centred_square():
    wide = Image.new("RGB", (1000, 500), (0, 255, 0))
    wide.paste((255, 0, 0), (200, 0, 800, 500))  # a red middle, 600 wide
    wide.paste((0, 0, 255), (800, 0, 1000, 500))
    img = _out(_encode(wide, "PNG"))
    # the square taken from the middle (x from 250 to 750) is all red, edge to edge
    for point in ((4, 4), (507, 4), (4, 507), (507, 507), (256, 256)):
        assert _dominant(img.getpixel(point)) == "red", point


def test_a_transparent_png_is_laid_on_white_not_black():
    rgba = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    img = _out(_encode(rgba, "PNG"))
    assert min(img.getpixel((256, 256))) > 240


def test_an_animated_or_other_format_is_refused_by_what_it_is_not_by_its_name():
    for fmt in ("GIF", "BMP", "TIFF"):
        data = _encode(Image.new("RGB", (40, 40), (1, 2, 3)), fmt)
        with pytest.raises(HTTPException) as err:
            photos.process(data)
        assert err.value.status_code == 422, fmt


# --- what is refused ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"hello, this is a text file renamed to .jpg",
        b"\x89PNG\r\n\x1a\n" + b"not really a png" * 10,
        b"\xff\xd8\xff\xe0" + b"\x00" * 20,
        bytes(range(256)) * 40,
    ],
    ids=["empty", "text", "png-header-only", "jpeg-header-only", "noise"],
)
def test_a_file_that_does_not_decode_is_a_422_never_a_500(data):
    with pytest.raises(HTTPException) as err:
        photos.process(data)
    assert err.value.status_code == 422


def test_a_truncated_photo_is_a_422():
    whole = _encode(Image.effect_noise((400, 400), 80).convert("RGB"), "JPEG")
    with pytest.raises(HTTPException) as err:
        photos.process(whole[: len(whole) // 2])
    assert err.value.status_code == 422


def test_an_image_over_40_megapixels_is_refused_before_its_pixels_are_decoded(monkeypatch):
    big = _encode(Image.new("L", (7000, 7000)), "PNG")  # 49 megapixels, a few dozen KB on the wire
    assert photos.MAX_PIXELS == 40_000_000
    decoded = []
    real_load = Image.Image.load

    def spy(self, *args, **kwargs):
        decoded.append(self.size)  # record, do not raise: process() turns any error into a 422
        return real_load(self, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "load", spy)
    with pytest.raises(HTTPException) as err:
        photos.process(big)
    assert err.value.status_code == 422
    assert decoded == [], "the pixels were decoded before the size was checked"


def test_the_pixel_limit_is_over_not_at(monkeypatch):
    monkeypatch.setattr(photos, "MAX_PIXELS", 100 * 100)
    photos.process(_encode(Image.new("RGB", (100, 100), (9, 9, 9)), "PNG"))
    with pytest.raises(HTTPException) as err:
        photos.process(_encode(Image.new("RGB", (101, 100), (9, 9, 9)), "PNG"))
    assert err.value.status_code == 422


# --- the signed link ----------------------------------------------------------------------------

PHOTO_ID = "0190f0f0-0000-7000-8000-0000000000f1"
NOON = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _key_of(url: str) -> str:
    path, _, query = url.partition("?")
    assert path == f"/people/photo/{PHOTO_ID}"
    assert query.startswith("key="), (
        "the parameter is named `key`: the log redaction hides that name"
    )
    return query[len("key=") :]


def test_the_link_names_the_photo_and_carries_a_key_of_a_fixed_shape():
    url, expires = photos.photo_url(PHOTO_ID, now=NOON)
    assert re.fullmatch(r"\d+\.[A-Za-z0-9_-]{43}", _key_of(url))
    assert expires.tzinfo is not None


def test_the_link_lasts_between_24_and_48_hours_and_ends_at_midnight_utc():
    for hour in (0, 1, 11, 23):
        now = NOON.replace(hour=hour, minute=59)
        _, expires = photos.photo_url(PHOTO_ID, now=now)
        assert now + timedelta(hours=24) <= expires <= now + PHOTO_LINK_MAX_AGE
        assert (expires.hour, expires.minute, expires.second) == (0, 0, 0)


def test_the_same_photo_has_the_same_link_all_day_so_the_browser_can_keep_it():
    first, _ = photos.photo_url(PHOTO_ID, now=NOON.replace(hour=0, minute=1))
    last, _ = photos.photo_url(PHOTO_ID, now=NOON.replace(hour=23, minute=59))
    assert first == last
    next_day, _ = photos.photo_url(PHOTO_ID, now=NOON + timedelta(days=1))
    assert next_day != first


def test_a_good_key_works_until_it_expires():
    url, expires = photos.photo_url(PHOTO_ID, now=NOON)
    key = _key_of(url)
    assert photos.verify_key(PHOTO_ID, key, now=NOON)
    assert photos.verify_key(PHOTO_ID, key, now=expires - timedelta(seconds=1))
    assert not photos.verify_key(PHOTO_ID, key, now=expires)
    assert not photos.verify_key(PHOTO_ID, key, now=expires + timedelta(days=30))


def test_a_key_is_good_for_its_own_photo_only():
    key = _key_of(photos.photo_url(PHOTO_ID, now=NOON)[0])
    assert not photos.verify_key("0190f0f0-0000-7000-8000-0000000000f2", key, now=NOON)


@pytest.mark.parametrize("key", ["", "nope", "1.", ".abc", "x.y", "9999999999.", "-1.AAAA"])
def test_nonsense_keys_are_refused_without_an_error(key):
    assert photos.verify_key(PHOTO_ID, key, now=NOON) is False


def test_a_tampered_expiry_or_signature_is_refused():
    stamp, _, sig = _key_of(photos.photo_url(PHOTO_ID, now=NOON)[0]).partition(".")
    later = f"{int(stamp) + 86400 * 365}.{sig}"
    assert not photos.verify_key(PHOTO_ID, later, now=NOON), "a longer life with the old signature"
    flipped = sig[:-1] + ("A" if sig[-1] != "A" else "B")
    assert not photos.verify_key(PHOTO_ID, f"{stamp}.{flipped}", now=NOON)


def test_the_signature_has_its_own_prefix_so_no_other_use_of_the_secret_can_stand_in_for_it():
    stamp, _, sig = _key_of(photos.photo_url(PHOTO_ID, now=NOON)[0]).partition(".")
    secret = photos._secret()
    unprefixed = hmac.new(secret, f"{PHOTO_ID}:{stamp}".encode(), hashlib.sha256).digest()
    import base64

    forged = base64.urlsafe_b64encode(unprefixed).rstrip(b"=").decode()
    assert not photos.verify_key(PHOTO_ID, f"{stamp}.{forged}", now=NOON)
    prefixed = hmac.new(secret, f"photo:{PHOTO_ID}:{stamp}".encode(), hashlib.sha256).digest()
    assert sig == base64.urlsafe_b64encode(prefixed).rstrip(b"=").decode()


def test_a_key_made_under_another_secret_is_refused(monkeypatch):
    key = _key_of(photos.photo_url(PHOTO_ID, now=NOON)[0])
    monkeypatch.setattr(photos, "_secret", lambda: b"a different secret entirely")
    assert not photos.verify_key(PHOTO_ID, key, now=NOON)

"""Profile photos (Week 13; contracts/chat/people.py; OPEN_QUESTIONS 58, 60, 61).

**What is stored.** Never what was uploaded. `process()` decodes the upload, turns it upright from its
rotation tag, drops everything else it carried (GPS, camera, thumbnail, colour profile), crops the middle
square and saves a NEW 512x512 JPEG. The picture a person sent is not kept.

**Where.** A `profile-photos` folder under `MEDIA_STORAGE_ROOT`, in the same `LocalDiskMediaStorage` the
voice notes use, and `users.photo` holds the photo's id (a server-made UUID7), never a path or a URL.
Deliberately NOT a `media_objects` row: that table is for audio, which is transcribed and deleted after
30 days by app/retention.py, and a profile photo must not be. The sweep deletes through those rows, so a
photo with none is out of its reach (tests/test_photo_storage.py proves it with a 60-day-old photo).

**Replacing.** Write the new file, commit the row, THEN delete the old file. A crash between the steps
leaves an orphan file, never a person pointing at a file that is gone.

**The link.** An `<img>` cannot send a Bearer token, so a photo is fetched with a signed link:
`/people/photo/{id}?key=<expiry>.<signature>`. The signature is an HMAC-SHA256 under `JWT_SECRET` over
`photo:<id>:<expiry>`: the `photo:` prefix is its own domain, so nothing else signed with that secret
(a session token, say) can stand in for it. The expiry is rounded to the next UTC midnight at least 24
hours away, so it is between 24 and 48 hours from now (`PHOTO_LINK_MAX_AGE` in the contract) and the same
photo has the SAME link all day, which lets the browser cache the picture. The query parameter is named
`key` because the log redaction (#269) hides that name. Links are never saved by a client.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import uuid
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.id import generate_uuid7
from app.media_storage import LocalDiskMediaStorage, MediaStorage

PHOTO_SIZE = 512
MAX_PIXELS = 40_000_000
"""More than this many pixels (width x height) is refused before any pixel is decoded."""
JPEG_QUALITY = 85
_ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
_FOLDER = "profile-photos"


def _refuse(detail: str) -> HTTPException:
    return HTTPException(status_code=422, detail=detail)


def process(data: bytes) -> bytes:
    """An upload in, a clean 512x512 JPEG out; HTTP 422 for anything that is not a usable photo.

    The format is whatever Pillow decodes the bytes as (JPEG, PNG or WebP): a file name or a
    Content-Type is never consulted. The size check reads only the header, so a huge image is refused
    before its pixels are decoded."""
    not_a_photo = "That file is not a photo this app can use. Send a JPEG, PNG or WebP picture."
    try:
        img = Image.open(io.BytesIO(data))
        if img.format not in _ALLOWED_FORMATS:
            raise _refuse(not_a_photo)
        width, height = img.size
        if width < 1 or height < 1 or width * height > MAX_PIXELS:
            raise _refuse("That photo is too large. Send one under 40 megapixels.")
        # Rotation FIRST: exif_transpose reads the Orientation tag and turns the pixels. Converting or
        # cropping first would apply the tag to the wrong picture, or lose it.
        img = ImageOps.exif_transpose(img)
        img = _flatten(img)
        img = ImageOps.fit(img, (PHOTO_SIZE, PHOTO_SIZE), method=Image.Resampling.LANCZOS)
        out = io.BytesIO()
        img.save(
            out, format="JPEG", quality=JPEG_QUALITY, optimize=True
        )  # no exif=, no icc_profile=
        return out.getvalue()
    except HTTPException:
        raise
    except Exception as exc:  # truncated, corrupt, a decompression bomb: anything is a 422
        raise _refuse(not_a_photo) from exc


def _flatten(img: Image.Image) -> Image.Image:
    """RGB, with any transparency laid on white (a plain convert would turn it black)."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        base = Image.new("RGB", rgba.size, (255, 255, 255))
        base.paste(rgba, mask=rgba.getchannel("A"))
        return base
    return img.convert("RGB")


# --- storage ------------------------------------------------------------------------------------


@lru_cache
def get_photo_storage() -> MediaStorage:
    return LocalDiskMediaStorage(str(Path(get_settings().MEDIA_STORAGE_ROOT) / _FOLDER))


def read_photo(photo_id: str) -> bytes | None:
    """The stored JPEG, or None. `photo_id` must be a UUID: anything else is None, so nothing a
    client sends ever reaches a file path."""
    try:
        uuid.UUID(photo_id)
    except (ValueError, AttributeError, TypeError):
        return None
    return get_photo_storage().get(photo_id)


def store_photo(session: Session, user_id: uuid.UUID, data: bytes) -> str:
    """Make, store and attach a person's photo; returns its id. Commits (the caller has nothing else
    pending on this session that it wants undone by a failed upload). Order: validate, write the new
    file, commit the row, delete the old file. HTTP 422 for a bad upload, with nothing changed;
    LookupError for an unknown person, or one whose account was erased meanwhile."""
    jpeg = process(data)
    from app.db.models import User  # late: this module is imported by tests that need no database

    user = session.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None or user.erased_at is not None:
        session.rollback()
        raise LookupError(f"no such user {user_id}")
    storage = get_photo_storage()
    old = user.photo
    new = str(generate_uuid7())
    storage.put(new, jpeg)
    try:
        user.photo = new
        session.commit()
    except BaseException:
        session.rollback()
        storage.delete(new)
        raise
    if old and old != new:
        storage.delete(old)
    return new


def remove_photo(session: Session, user_id: uuid.UUID) -> None:
    """Clear a person's photo and delete its file (after the row is committed). No photo is not an
    error."""
    from app.db.models import User

    user = session.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None or user.photo is None:
        session.rollback()
        return
    old = user.photo
    user.photo = None
    session.commit()
    get_photo_storage().delete(old)


# --- the signed link ----------------------------------------------------------------------------


def _secret() -> bytes:
    return get_settings().JWT_SECRET.encode("utf-8")


def _sign(photo_id: str, expiry: int) -> str:
    digest = hmac.new(_secret(), f"photo:{photo_id}:{expiry}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _expiry(now: datetime) -> datetime:
    """The next UTC midnight at least 24 hours away: between 24 and 48 hours from `now`, and the same
    for the whole of a day."""
    soon = now.astimezone(UTC) + timedelta(hours=24)
    midnight = soon.replace(hour=0, minute=0, second=0, microsecond=0)
    return soon if soon == midnight else midnight + timedelta(days=1)


def photo_url(photo_id: str, *, now: datetime | None = None) -> tuple[str, datetime]:
    """`(relative url with its key, when the key stops working)`."""
    expires = _expiry(now or datetime.now(UTC))
    stamp = int(expires.timestamp())
    return f"/people/photo/{photo_id}?key={stamp}.{_sign(photo_id, stamp)}", expires


def verify_key(photo_id: str, key: str, *, now: datetime | None = None) -> bool:
    """True only for a key this server made for THIS photo that has not expired. Nonsense is False,
    never an exception."""
    stamp_text, dot, signature = (key or "").partition(".")
    # the length first: int() raises on a number of thousands of digits
    if not dot or len(stamp_text) > 12 or not stamp_text.isascii() or not stamp_text.isdigit():
        return False
    if not signature:
        return False
    stamp = int(stamp_text)
    if not hmac.compare_digest(
        signature.encode("utf-8", "replace"), _sign(photo_id, stamp).encode()
    ):
        return False
    return datetime.fromtimestamp(stamp, tz=UTC) > (now or datetime.now(UTC))

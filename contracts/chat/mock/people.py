"""`GET /people`, the signed photo link, and `PUT/DELETE /me/photo` in the mock chat gateway.

Same rules and status codes as contracts/chat/people.py says the real gateway has. What the mock
cannot show: it stores the bytes it is given (the real gateway re-encodes to a 512x512 JPEG with no
metadata), and a "signed" link is a made-up key, not an HMAC. In memory, resets on restart.
"""

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response

from contracts.chat.circles import CircleKind
from contracts.chat.people import MAX_PHOTO_UPLOAD_BYTES, PeopleList, Person, PhotoOut

router = APIRouter(tags=["people"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


_photos: dict[str, bytes] = {}  # photo id -> the bytes
_user_photo: dict[str, str] = {}  # user id -> photo id


def reset() -> None:
    _photos.clear()
    _user_photo.clear()


def _looks_like_an_image(data: bytes) -> bool:
    """JPEG, PNG or WebP by what the bytes are. (The real gateway asks Pillow to decode them.)"""
    return (
        data.startswith(b"\xff\xd8\xff")
        or data.startswith(b"\x89PNG\r\n\x1a\n")
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
    )


def _expiry(now: datetime) -> datetime:
    """The next UTC midnight at least 24 hours away: between 24 and 48 hours from now, and the same
    all day, so a photo's link stays the same and the browser can keep it."""
    soon = now + timedelta(hours=24)
    midnight = soon.replace(hour=0, minute=0, second=0, microsecond=0)
    return soon if soon == midnight else midnight + timedelta(days=1)


def _key(photo_id: str, expires: datetime) -> str:
    stamp = int(expires.timestamp())
    digest = hashlib.sha256(f"mock-photo:{photo_id}:{stamp}".encode()).hexdigest()[:24]
    return f"{stamp}.{digest}"


def _key_is_good(photo_id: str, key: str) -> bool:
    stamp, _, _digest = key.partition(".")
    if len(stamp) > 12 or not stamp.isascii() or not stamp.isdigit():
        return False
    expires = datetime.fromtimestamp(int(stamp), tz=timezone.utc)
    return key == _key(photo_id, expires) and expires > _now()


def link_for(photo_id: str) -> PhotoOut:
    expires = _expiry(_now())
    return PhotoOut(
        photo_url=f"/people/photo/{photo_id}?key={_key(photo_id, expires)}", expires_at=expires
    )


def check_image(data: bytes) -> None:
    if len(data) > MAX_PHOTO_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="That photo is too large")
    if not data or not _looks_like_an_image(data):
        raise HTTPException(status_code=422, detail="That file is not a JPEG, PNG or WebP image")


def set_photo(user_id: str, data: bytes) -> PhotoOut:
    """Validate, store, and replace any earlier photo of that person (whose link then reads 404)."""
    check_image(data)
    old = _user_photo.pop(user_id, None)
    if old is not None:
        _photos.pop(old, None)
    photo_id = str(uuid.uuid4())
    _photos[photo_id] = data
    _user_photo[user_id] = photo_id
    return link_for(photo_id)


def _name_of(user_id: str) -> str:
    from contracts.chat.mock import admin_org as mock_admin

    user = mock_admin._users.get(user_id)
    return user.name if user is not None else "You"


def _visible_to(caller: str) -> list[str]:
    """Yourself, everyone who shares a GROUP circle with you, and your family-setup partner(s)."""
    from contracts.chat.mock import app as mock_app
    from contracts.chat.mock import family as mock_family

    seen = {caller: None}
    for circle_id, memberships in mock_app._memberships.items():
        circle = mock_app._circles.get(circle_id)
        if circle is None or circle.kind is not CircleKind.GROUP:
            continue
        if any(m.user_id == caller for m in memberships):
            for m in memberships:
                seen.setdefault(m.user_id, None)
    for setter, elder in mock_family.pairs():
        if caller == setter:
            seen.setdefault(elder, None)
        if caller == elder:
            seen.setdefault(setter, None)
    return list(seen)


@router.get("/people", response_model=PeopleList)
def list_people(x_mock_user_id: str = Header(default="mock-user-1")) -> PeopleList:
    items = []
    for user_id in _visible_to(x_mock_user_id):
        photo_id = _user_photo.get(user_id)
        items.append(
            Person(
                id=user_id,
                name=_name_of(user_id),
                photo_url=link_for(photo_id).photo_url if photo_id else None,
            )
        )
    return PeopleList(items=items)


@router.get("/people/photo/{photo_id}")
def get_photo(photo_id: str, key: str = Query(default="")) -> Response:
    if not _key_is_good(photo_id, key):
        raise HTTPException(status_code=404, detail="No such photo")
    data = _photos.get(photo_id)
    if data is None:
        raise HTTPException(status_code=404, detail="No such photo")
    return Response(content=data, media_type="image/jpeg")


@router.get("/me/photo", response_model=PhotoOut)
def get_my_photo(x_mock_user_id: str = Header(default="mock-user-1")) -> PhotoOut:
    photo_id = _user_photo.get(x_mock_user_id)
    if photo_id is None:
        raise HTTPException(status_code=404, detail="No photo")
    return link_for(photo_id)


@router.put("/me/photo", response_model=PhotoOut)
async def put_my_photo(request: Request, x_mock_user_id: str = Header(default="mock-user-1")):
    return set_photo(x_mock_user_id, await request.body())


@router.delete("/me/photo", status_code=204)
def delete_my_photo(x_mock_user_id: str = Header(default="mock-user-1")) -> Response:
    photo_id = _user_photo.pop(x_mock_user_id, None)
    if photo_id is not None:
        _photos.pop(photo_id, None)
    return Response(status_code=204)

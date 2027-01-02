"""The Curated Sharing Library (contracts/chat/library.py): list, add and change items, and
upload and fetch their files. The `/admin` routes are for site admins (app/admin_org.py's
`require_admin`); `GET /library/items` is the approved items, for anyone signed in.

Two rules go beyond the contract's mock: a patch naming `kind`, `media_ref` or
`karaoke_song_id` is refused rather than ignored, and a bhajan whose song has no recording
cannot be approved (409) and is never in the elders' list.

`approved_by` in the table keeps the FIRST approver even after approval is withdrawn, so
approving again does not replace them. The contract shows it only while the item is approved.
"""

from __future__ import annotations

import logging
import uuid

from contracts.chat.library import (
    LIBRARY_AUDIO_TYPES,
    LIBRARY_IMAGE_TYPES,
    MAX_LIBRARY_MEDIA_BYTES,
    LibraryElderItem,
    LibraryElderList,
    LibraryItem,
    LibraryItemCreate,
    LibraryItemList,
    LibraryItemPatch,
    LibraryItemSaved,
    LibraryKind,
    LibraryMediaOut,
    LibraryMediaType,
)
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import model_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.admin_org import require_admin
from app.auth import bearer, get_current_user
from app.db import library as store
from app.db.base import get_db
from app.db.karaoke import KaraokeSong
from app.db.models import User as DbUser
from app.id import generate_uuid7
from app.library_images import prepare_picture
from app.media import read_body_capped
from app.media_storage import get_media_storage
from app.models import User
from app.tokens import looks_like_jwt

router = APIRouter(tags=["library"])
logger = logging.getLogger(__name__)

_FIXED = ("kind", "media_ref", "karaoke_song_id")


class _Patch(LibraryItemPatch):
    @model_validator(mode="before")
    @classmethod
    def _what_it_points_at_is_fixed(cls, data: object) -> object:
        if isinstance(data, dict) and (sent := [name for name in _FIXED if name in data]):
            raise ValueError(f"{', '.join(sent)} cannot be changed")
        return data


def _item_out(row: store.LibraryItem) -> LibraryItem:
    return LibraryItem(
        id=str(row.id),
        kind=row.kind,
        titles=row.titles,
        category=row.category,
        media_ref=row.media_ref,
        karaoke_song_id=None if row.karaoke_song_id is None else str(row.karaoke_song_id),
        approved=row.approved,
        approved_by=row.approved_by if row.approved else None,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _find(db: Session, model: type, value: str):
    """The row with this id, or None, also when the id is not a UUID at all."""
    try:
        key = uuid.UUID(value)
    except ValueError:
        return None
    return db.get(model, key)


def _file_ref(db: Session, kind: LibraryKind, media_ref: str) -> str:
    """The stored form of `library:<library_files.id>`, once the file is known to fit."""
    scheme, _, key = media_ref.partition(":")
    file = _find(db, store.LibraryFile, key) if scheme == "library" else None
    if file is None:
        raise HTTPException(status_code=422, detail="media_ref is not an uploaded library file")
    if kind is LibraryKind.IMAGE and file.content_type not in LIBRARY_IMAGE_TYPES:
        raise HTTPException(status_code=422, detail="an image item needs an image file")
    return f"library:{file.id}"


@router.get("/admin/library", response_model=LibraryItemList)
def list_items(
    _admin: DbUser = Depends(require_admin), db: Session = Depends(get_db)
) -> LibraryItemList:
    item = store.LibraryItem
    rows = db.scalars(select(item).order_by(item.created_at.desc(), item.id.desc()))
    return LibraryItemList(items=[_item_out(row) for row in rows])


@router.post("/admin/library", response_model=LibraryItemSaved, status_code=201)
def add_item(
    body: LibraryItemCreate,
    _admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> LibraryItemSaved:
    row = store.LibraryItem(kind=body.kind.value, titles=body.titles, category=body.category)
    if body.kind is LibraryKind.BHAJAN:
        song = _find(db, KaraokeSong, body.karaoke_song_id)
        if song is None:
            raise HTTPException(status_code=422, detail="karaoke_song_id is not a karaoke song")
        row.karaoke_song_id = song.id
    else:
        row.media_ref = _file_ref(db, body.kind, body.media_ref)
    db.add(row)
    db.commit()
    db.refresh(row)
    return LibraryItemSaved(item=_item_out(row))


@router.patch("/admin/library/{item_id}", response_model=LibraryItemSaved)
def patch_item(
    item_id: str,
    body: _Patch,
    admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> LibraryItemSaved:
    row = _find(db, store.LibraryItem, item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Library item not found")
    # Locked, so two admins approving at once cannot both be recorded as first.
    db.refresh(row, with_for_update=True)
    # Checked before anything changes, so a refused patch changes nothing.
    song_id = row.karaoke_song_id
    if body.approved and song_id and db.get(KaraokeSong, song_id).audio_type is None:
        raise HTTPException(status_code=409, detail="The song has no recording yet")
    if body.titles is not None:
        row.titles = body.titles
    if body.category is not None:
        row.category = body.category
    if body.approved is not None:
        row.approved = body.approved
        if body.approved and row.approved_by is None:
            row.approved_by = str(admin.id)
    db.commit()
    db.refresh(row)
    return LibraryItemSaved(item=_item_out(row))


def _sniff(data: bytes) -> str | None:
    """The type the file's own first bytes say it is, if it is one the library takes."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    # MP3: an ID3 tag, or straight into a frame (eleven set bits).
    if data.startswith(b"ID3") or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "audio/mpeg"
    if data.startswith(b"OggS"):
        return "audio/ogg"
    if data[4:8] == b"ftyp":
        return "audio/mp4"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "audio/webm"
    return None


def _refused_type() -> HTTPException:
    return HTTPException(status_code=415, detail="Images and audio only, matching Content-Type")


@router.post("/admin/library/media", response_model=LibraryMediaOut, status_code=201)
async def upload_media(
    request: Request,
    _admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> LibraryMediaOut:
    declared = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if declared not in LIBRARY_IMAGE_TYPES + LIBRARY_AUDIO_TYPES:
        raise _refused_type()
    data = await read_body_capped(request, MAX_LIBRARY_MEDIA_BYTES)
    if not data:
        raise HTTPException(status_code=422, detail="empty upload")
    content_type = _sniff(data)
    if content_type != declared:
        raise _refused_type()
    if content_type in LIBRARY_IMAGE_TYPES:
        # Decoding is slow enough to stall every other request if done on the event loop.
        data = await run_in_threadpool(prepare_picture, data, content_type)

    file_id = generate_uuid7()
    storage = get_media_storage()
    storage.put(str(file_id), data)
    try:
        db.add(
            store.LibraryFile(
                id=file_id,
                content_type=content_type,
                size_bytes=len(data),
                storage_key=str(file_id),
            )
        )
        db.commit()
    except Exception:
        storage.delete(str(file_id))  # never leave bytes that no row points at
        raise
    return LibraryMediaOut(media_ref=f"library:{file_id}", content_type=content_type)


@router.get("/library/media/{ref}")
def fetch_media(
    ref: str,
    user: User = Depends(get_current_user),
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> Response:
    # As on the /admin routes, an admin needs a SIGNED token: in legacy mode a bare UUID is
    # "that user", which must not open unapproved files.
    is_admin = user.role == "admin" and creds is not None and looks_like_jwt(creds.credentials)
    file = _find(db, store.LibraryFile, ref)
    if file is not None and not is_admin:
        item = store.LibraryItem
        used = select(item.id).where(item.media_ref == f"library:{file.id}", item.approved)
        if db.scalars(used.limit(1)).first() is None:
            file = None
    # Unknown and not-yet-approved answer alike, so an id cannot be probed.
    if file is None:
        raise HTTPException(status_code=404, detail="media not found")
    data = get_media_storage().get(file.storage_key)
    if data is None:
        raise HTTPException(status_code=500, detail="media row exists but its bytes are missing")
    return Response(
        content=data,
        media_type=file.content_type,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private"},
    )


def _media_type(db: Session, media_ref: str) -> LibraryMediaType | None:
    """From the type sniffed at upload, or None when the file's row is gone."""
    file = _find(db, store.LibraryFile, media_ref.removeprefix("library:"))
    if file is None:
        return None
    if file.content_type in LIBRARY_IMAGE_TYPES:
        return LibraryMediaType.IMAGE
    return LibraryMediaType.AUDIO


@router.get("/library/items", response_model=LibraryElderList)
def list_approved(
    kind: LibraryKind | None = None,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LibraryElderList:
    item = store.LibraryItem
    query = select(item).where(item.approved).order_by(item.created_at.desc(), item.id.desc())
    # A bhajan approved before its song had to have a recording is left out too.
    recorded = select(KaraokeSong.id).where(KaraokeSong.audio_type.is_not(None))
    query = query.where(or_(item.karaoke_song_id.is_(None), item.karaoke_song_id.in_(recorded)))
    if kind is not None:
        query = query.where(item.kind == kind.value)
    shown = []
    for row in db.scalars(query):
        media_type = None
        if row.media_ref is not None:
            media_type = _media_type(db, row.media_ref)
            if media_type is None:
                logger.warning("library item %s left out: its file row is missing", row.id)
                continue
        shown.append(
            LibraryElderItem(
                id=str(row.id),
                kind=row.kind,
                titles=row.titles,
                category=row.category,
                media_ref=row.media_ref,
                karaoke_song_id=None if row.karaoke_song_id is None else str(row.karaoke_song_id),
                media_type=media_type,
            )
        )
    return LibraryElderList(items=shown)

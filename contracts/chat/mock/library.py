"""
The Curated Sharing Library in the mock chat gateway: the rules of
contracts/chat/library.py. It does not check that a media_ref or karaoke song
exists, and does not inspect uploaded bytes. In-memory.

"Signed in" here means any `Authorization: Bearer ...` header (the token is not checked), or
`X-Mock-Role: admin`.
"""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import model_validator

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
from contracts.chat.mock import admin_org as mock_admin

router = APIRouter(tags=["library"])

_items: dict[str, LibraryItem] = {}
_media: dict[str, tuple[bytes, str]] = {}
# Kept through a withdrawal, which the item itself cannot show: approved_by is None there.
_first_approvers: dict[str, str] = {}

_FIXED = ("kind", "media_ref", "karaoke_song_id")


def _signed_in(
    authorization: str | None = Header(default=None),
    x_mock_role: str | None = Header(default=None),
) -> bool:
    """Refuses a caller who is not signed in; says whether they are an admin."""
    is_admin = (x_mock_role or "").lower() == "admin"
    scheme, _, token = (authorization or "").partition(" ")
    if not is_admin and not (scheme.lower() == "bearer" and token.strip()):
        raise HTTPException(status_code=401, detail="Not authenticated")
    return is_admin


class _Patch(LibraryItemPatch):
    @model_validator(mode="before")
    @classmethod
    def _what_it_points_at_is_fixed(cls, data: object) -> object:
        if isinstance(data, dict) and (sent := [name for name in _FIXED if name in data]):
            raise ValueError(f"{', '.join(sent)} cannot be changed")
        return data


def reset() -> None:
    _items.clear()
    _media.clear()
    _first_approvers.clear()


@router.post("/admin/library", response_model=LibraryItemSaved, status_code=201)
def add_item(
    body: LibraryItemCreate, _admin: str = Depends(mock_admin._require_admin)
) -> LibraryItemSaved:
    now = datetime.now(timezone.utc)
    item = LibraryItem(
        **body.model_dump(exclude={"contract_version"}),
        id=str(uuid.uuid4()),
        approved=False,
        created_at=now,
        updated_at=now,
    )
    _items[item.id] = item
    return LibraryItemSaved(item=item)


@router.get("/admin/library", response_model=LibraryItemList)
def list_items(_admin: str = Depends(mock_admin._require_admin)) -> LibraryItemList:
    return LibraryItemList(items=list(reversed(_items.values())))


@router.patch("/admin/library/{item_id}", response_model=LibraryItemSaved)
def patch_item(
    item_id: str, body: _Patch, admin_id: str = Depends(mock_admin._require_admin)
) -> LibraryItemSaved:
    item = _items.get(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Library item not found")
    changes = body.model_dump(exclude={"contract_version"}, exclude_none=True)
    if "approved" in changes:
        # Approving again, withdrawn in between or not, keeps the first approver.
        changes["approved_by"] = (
            _first_approvers.setdefault(item_id, admin_id) if changes["approved"] else None
        )
    if changes:
        item = item.model_copy(update={**changes, "updated_at": datetime.now(timezone.utc)})
        _items[item_id] = item
    return LibraryItemSaved(item=item)


@router.post("/admin/library/media", response_model=LibraryMediaOut, status_code=201)
async def upload_media(
    request: Request, _admin: str = Depends(mock_admin._require_admin)
) -> LibraryMediaOut:
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in LIBRARY_IMAGE_TYPES + LIBRARY_AUDIO_TYPES:
        raise HTTPException(status_code=415, detail="Images and audio only")
    data = await request.body()
    if not data:
        raise HTTPException(status_code=422, detail="empty upload")
    if len(data) > MAX_LIBRARY_MEDIA_BYTES:
        raise HTTPException(status_code=413, detail="File too large")
    ref = str(uuid.uuid4())
    _media[ref] = (data, content_type)
    return LibraryMediaOut(media_ref=f"library:{ref}", content_type=content_type)


@router.get("/library/media/{ref}")
def fetch_media(ref: str, is_admin: bool = Depends(_signed_in)) -> Response:
    stored = _media.get(ref)
    approved = any(i.approved and i.media_ref == f"library:{ref}" for i in _items.values())
    if stored is None or not (approved or is_admin):
        raise HTTPException(status_code=404, detail="media not found")
    data, content_type = stored
    return Response(content=data, media_type=content_type)


def _elder_item(item: LibraryItem) -> LibraryElderItem:
    media_type = None
    if item.media_ref is not None:
        stored = _media.get(item.media_ref.removeprefix("library:"))
        # A greeting whose ref was never uploaded here counts as a picture.
        audio = item.kind is LibraryKind.GREETING and stored and stored[1] in LIBRARY_AUDIO_TYPES
        media_type = LibraryMediaType.AUDIO if audio else LibraryMediaType.IMAGE
    shown = {"id", "kind", "titles", "category", "media_ref", "karaoke_song_id"}
    return LibraryElderItem(**item.model_dump(include=shown), media_type=media_type)


@router.get("/library/items", response_model=LibraryElderList)
def list_approved(
    kind: LibraryKind | None = None, _admin: bool = Depends(_signed_in)
) -> LibraryElderList:
    return LibraryElderList(
        items=[
            _elder_item(item)
            for item in reversed(_items.values())
            if item.approved and (kind is None or item.kind is kind)
        ]
    )

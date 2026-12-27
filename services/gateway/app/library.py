"""The Curated Sharing Library, admin side (contracts/chat/library.py): list, add and change
items. All three routes are for site admins (app/admin_org.py's `require_admin`).

Two rules go beyond the contract's mock: the list shows unapproved items first, and a patch
naming `kind`, `media_ref` or `karaoke_song_id` is refused rather than ignored.

`approved_by` in the table keeps the FIRST approver even after approval is withdrawn, so
approving again does not replace them. The contract shows it only while the item is approved.
"""

from __future__ import annotations

import uuid

from contracts.chat.library import (
    LIBRARY_IMAGE_TYPES,
    LibraryItem,
    LibraryItemCreate,
    LibraryItemList,
    LibraryItemPatch,
    LibraryItemSaved,
    LibraryKind,
)
from fastapi import APIRouter, Depends, HTTPException
from pydantic import model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin_org import require_admin
from app.db import library as store
from app.db.base import get_db
from app.db.karaoke import KaraokeSong
from app.db.models import User as DbUser

router = APIRouter(tags=["library"])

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
    rows = db.scalars(select(item).order_by(item.approved, item.created_at.desc(), item.id.desc()))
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

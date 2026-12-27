"""
The Curated Sharing Library, admin side: images, greetings and bhajans that a
site admin uploads, categorises and approves.

`POST /admin/library` adds an item, **unapproved**; `GET /admin/library` lists
every item, newest first; `PATCH /admin/library/{id}` edits its titles or
category and approves it (or withdraws approval). All three are for admins only.
`kind` and what the item points at are fixed once made.

An `image` or `greeting` item points at a file of the library's own:
`POST /admin/library/media` (admins only) takes the raw bytes as the body, their
type in `Content-Type` (one of LIBRARY_IMAGE_TYPES or LIBRARY_AUDIO_TYPES, else
415; at most MAX_LIBRARY_MEDIA_BYTES, else 413; empty 422) and answers
`LibraryMediaOut`. `GET /library/media/{ref}`, where `ref` is the part of
`media_ref` after `library:`, returns the bytes to anyone signed in once an
approved item uses them, and to admins before that; otherwise 404. This is not
`/media`: that takes audio only and deletes it after the retention period.

A `bhajan` item points at a karaoke song (contracts/chat/karaoke.py) and holds
no file: the recording and lyrics stay there.

`GET /library/items` is the elders' list, for anyone signed in: approved items only,
newest first, one kind if `?kind=` is given. It answers `LibraryElderList`, which says
nothing about approval or dates.

Titles are keyed by a bare language subtag (`te`, `hi`, `en`): see LANGUAGE_PATTERN.
"""

from __future__ import annotations

import re
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, field_validator, model_validator

from contracts.chat.common import VersionedModel, validate_media_uri
from contracts.chat.renderings import LANGUAGE_PATTERN

MAX_LIBRARY_TITLE_CHARS = 120
MAX_LIBRARY_CATEGORY_CHARS = 60
LIBRARY_IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")
LIBRARY_AUDIO_TYPES = ("audio/mpeg", "audio/ogg", "audio/mp4", "audio/webm")
MAX_LIBRARY_MEDIA_BYTES = 5_000_000


class LibraryKind(str, Enum):
    IMAGE = "image"
    GREETING = "greeting"
    BHAJAN = "bhajan"


def _clean(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


def _clean_titles(titles: dict[str, str]) -> dict[str, str]:
    if not titles:
        raise ValueError("at least one title is needed")
    if not all(re.fullmatch(LANGUAGE_PATTERN, language) for language in titles):
        raise ValueError("titles are keyed by a language code such as te, hi or en")
    cleaned = {language: _clean(title) for language, title in titles.items()}
    if any(len(title) > MAX_LIBRARY_TITLE_CHARS for title in cleaned.values()):
        raise ValueError(f"a title is at most {MAX_LIBRARY_TITLE_CHARS} characters")
    return cleaned


class _LibraryTarget(BaseModel):
    """What an item points at, which depends on its kind."""

    kind: LibraryKind
    media_ref: str | None = None
    karaoke_song_id: str | None = Field(default=None, min_length=1)

    @field_validator("media_ref")
    @classmethod
    def _ref_is_scheme_qualified(cls, value: str | None) -> str | None:
        return None if value is None else validate_media_uri(value)

    @model_validator(mode="after")
    def _target_matches_kind(self) -> _LibraryTarget:
        if self.kind is LibraryKind.BHAJAN:
            if self.karaoke_song_id is None or self.media_ref is not None:
                raise ValueError("a bhajan needs karaoke_song_id and no media_ref")
        elif self.media_ref is None or self.karaoke_song_id is not None:
            raise ValueError(f"a {self.kind.value} needs media_ref and no karaoke_song_id")
        return self


class LibraryItem(_LibraryTarget):
    """An item as the admin sees it. `approved_by` is set exactly when `approved` is."""

    id: str
    titles: dict[str, str]
    category: str = Field(min_length=1, max_length=MAX_LIBRARY_CATEGORY_CHARS)
    approved: bool
    approved_by: str | None = None
    created_at: datetime
    updated_at: datetime

    _titles = field_validator("titles")(_clean_titles)

    @model_validator(mode="after")
    def _approver_iff_approved(self) -> LibraryItem:
        if self.approved != (self.approved_by is not None):
            raise ValueError("approved_by is set exactly when the item is approved")
        return self


class LibraryItemCreate(VersionedModel, _LibraryTarget):
    """Request body for `POST /admin/library`."""

    titles: dict[str, str]
    category: str = Field(max_length=MAX_LIBRARY_CATEGORY_CHARS)

    _titles = field_validator("titles")(_clean_titles)
    _category = field_validator("category")(_clean)


class LibraryItemPatch(VersionedModel):
    """Request body for `PATCH /admin/library/{id}`: only the fields sent change.
    `titles` replaces all the titles, so send every one to keep."""

    titles: dict[str, str] | None = None
    category: str | None = Field(default=None, max_length=MAX_LIBRARY_CATEGORY_CHARS)
    approved: bool | None = None

    @field_validator("titles")
    @classmethod
    def _titles_if_sent(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        return None if value is None else _clean_titles(value)

    @field_validator("category")
    @classmethod
    def _category_if_sent(cls, value: str | None) -> str | None:
        return None if value is None else _clean(value)


class LibraryItemSaved(VersionedModel):
    """Response for adding or changing one item."""

    item: LibraryItem


class LibraryItemList(VersionedModel):
    """Response for `GET /admin/library`, newest first."""

    items: list[LibraryItem]


class LibraryMediaOut(VersionedModel):
    """Response for `POST /admin/library/media`: the `media_ref` to put in
    `LibraryItemCreate`."""

    media_ref: str
    content_type: str

    @field_validator("media_ref")
    @classmethod
    def _ref_is_scheme_qualified(cls, value: str) -> str:
        return validate_media_uri(value)


class LibraryMediaType(str, Enum):
    """What an item's file is, so a client knows to show it or play it."""

    IMAGE = "image"
    AUDIO = "audio"


class LibraryElderItem(_LibraryTarget):
    """An approved item as an elder sees it. `media_type` is null for a bhajan, which has no
    file; the exact MIME type comes with the file."""

    id: str
    titles: dict[str, str]
    category: str = Field(min_length=1, max_length=MAX_LIBRARY_CATEGORY_CHARS)
    media_type: LibraryMediaType | None = None

    _titles = field_validator("titles")(_clean_titles)

    @model_validator(mode="after")
    def _media_type_matches_kind(self) -> LibraryElderItem:
        if (self.media_type is None) != (self.kind is LibraryKind.BHAJAN):
            raise ValueError("media_type is set exactly when the item has a file")
        if self.kind is LibraryKind.IMAGE and self.media_type is not LibraryMediaType.IMAGE:
            raise ValueError("an image item's file is an image")
        return self


class LibraryElderList(VersionedModel):
    """Response for `GET /library/items`, newest first."""

    items: list[LibraryElderItem]

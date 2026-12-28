"""
Thought for the Day (proposal §7.6): written once, read and heard by every elder
at their chosen hour in their own language.

A site admin saves a thought as a **draft**, checks each language's text and
audio, then **publishes** it. Nothing reaches an elder before that. There is one
thought per date: saving again replaces the draft; a published one is fixed (409).

Thoughts are written in English for now (the render service translates from
English). `source_language` is on the wire so more can be accepted later.

The delivery hour is its own resource (`/me/thought-settings`), in the person's
own time zone (`/me/settings` `timezone`; `Asia/Kolkata` if they have none).
"""

from __future__ import annotations

from datetime import date as Date
from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, StrictInt, field_validator

from contracts.chat.common import VersionedModel
from contracts.chat.renderings import Rendering

MAX_THOUGHT_CHARS = 500
DEFAULT_DELIVERY_HOUR = 7


class ThoughtStatus(str, Enum):
    DRAFT = "draft"
    PUBLISHED = "published"


class ThoughtCreate(VersionedModel):
    """Request body for `POST /admin/thoughts`."""

    date: Date
    text: str = Field(max_length=MAX_THOUGHT_CHARS)
    source_language: Literal["en"] = "en"

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be blank")
        return value.strip()


class ThoughtOut(BaseModel):
    """A thought as the admin sees it. `renderings` holds the languages that are
    ready; a draft may still be missing some."""

    id: str
    date: Date
    text: str
    source_language: str
    status: ThoughtStatus
    renderings: list[Rendering] = []
    created_by: str
    created_at: datetime
    published_at: datetime | None = None


class ThoughtSaved(VersionedModel):
    """Response for saving, reading or publishing one thought."""

    thought: ThoughtOut


class ThoughtList(VersionedModel):
    """Response for `GET /admin/thoughts?from=&to=`, oldest date first."""

    items: list[ThoughtOut]


class TodayThought(BaseModel):
    """Today's published thought in the reader's language. `translated` is False
    when `rendering` is the source text because no translation could be made."""

    id: str
    date: Date
    rendering: Rendering
    translated: bool


class TodayThoughtOut(VersionedModel):
    """Response for `GET /thoughts/today`; `thought` is null when there is none."""

    thought: TodayThought | None = None


class ThoughtSettings(VersionedModel):
    """Body of `GET` and `PUT /me/thought-settings`."""

    delivery_hour: StrictInt = Field(default=DEFAULT_DELIVERY_HOUR, ge=0, le=23)

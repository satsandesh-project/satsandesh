"""Teaching the filter from the console (proposal section 7.3): a moderator marks a
wrongly held message as "not a problem" and its English pivot becomes an exemplar.

    POST /console/exemplars                    create from a held message
    GET  /console/exemplars                    list, newest first
    POST /console/exemplars/{id}/deactivate    stop applying it
    GET  /console/exemplars/false-hold-rate    the console's tile

Moderators and admins only, with a signed token. Creating an exemplar does not release the
message; the console calls the existing release route after it. A message that was not held
by a classifier verdict, or was judged harmful, is refused with 409.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from contracts.chat.common import VersionedModel

ExemplarLabel = Literal["A_DEVOTIONAL", "B_ORGANIZATIONAL"]


class ExemplarCreate(VersionedModel):
    message_id: uuid.UUID
    label: ExemplarLabel = "A_DEVOTIONAL"


class ExemplarOut(VersionedModel):
    id: uuid.UUID
    text: str = Field(description="The English pivot the classifier read.")
    label: ExemplarLabel
    added_by: uuid.UUID
    active: bool
    source_message_id: uuid.UUID | None = None
    created_at: datetime


class ExemplarList(VersionedModel):
    items: list[ExemplarOut]


class FalseHoldRate(BaseModel):
    """Of the classifier's holds a moderator decided in the last `window_days`, the share
    released. Failure holds (no model verdict) are not counted."""

    window_days: int
    reviewed: int = Field(ge=0)
    released: int = Field(ge=0)
    rate: float | None = Field(default=None, description="Null when nothing was reviewed.")

"""Appeals and the 72-hour quarantine (proposal §7.3, §15: never a silent deletion).

A message that was held or blocked is *quarantined*: its original stays for 72 hours from the
moment it was held or blocked (`quarantine_until`). Inside that time the sender may ask a human to
look again, once. After it, with no appeal open, the original is purged (kept: the moderation
trail, which holds no message text). An appeal that is still open keeps the original until a
moderator resolves it.

    POST /messages/{id}/appeal                 the sender, once per message    -> AppealOut (201)
    GET  /messages/{id}/appeal                 the sender, their own           -> AppealOut
    GET  /moderation/appeals?status=open       a moderator or admin            -> AppealQueueOut
    POST /moderation/appeals/{id}/resolve      a moderator or admin            -> AppealResolveOut

What the gateway enforces (the mock does the same):

- only the AUTHOR may appeal and read their appeal; anyone else gets 404, as for a message that does
  not exist, so the route does not say which messages exist;
- only a message that is `held` or `blocked`, and still inside its quarantine, can be appealed
  (409 otherwise); a second appeal on the same message is a 409 too, whatever the first one's
  outcome;
- resolving is a moderator's or admin's (403 otherwise) and only while the appeal is open (409
  otherwise). `overturned` releases the message exactly as `POST /moderation/messages/{id}/release`
  does (it is delivered); `upheld` leaves it blocked or held as it was and ends the quarantine's
  wait: the original is purged at `quarantine_until`, or at the next sweep if that has passed;
- nobody decides their own appeal: a moderator or admin gets 403 for resolving it, and for
  releasing or blocking their own message while its appeal is open;
- the 72 hours start at each hold or block, so a held message that is later blocked gets the full
  72 hours again;
- every resolution appends an event to the message's moderation trail, so the trail shows who
  decided and why;
- the sender is told the outcome in their own language (`outcome_notice`), on the durable record,
  not only on a WebSocket frame, because an elder is often offline when a moderator acts. The
  moderator's identity and note are never shown to the sender.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

from contracts.chat.common import VersionedModel
from contracts.chat.moderation import ModerationQueueItem
from contracts.chat.renderings import LANGUAGE_PATTERN

QUARANTINE = timedelta(hours=72)
"""How long a held or blocked message's original is kept, counted from the hold or the block."""

APPEAL_REASON_MAX = 1000
RESOLUTION_NOTE_MAX = 2000


class AppealStatus(str, Enum):
    """`open` waits for a human. `overturned`: the moderator agreed, and the message was released.
    `upheld`: the moderator did not agree; the message stays as it was."""

    OPEN = "open"
    UPHELD = "upheld"
    OVERTURNED = "overturned"


class AppealCreate(VersionedModel):
    """Request body for `POST /messages/{message_id}/appeal`."""

    reason: str = Field(
        min_length=1,
        max_length=APPEAL_REASON_MAX,
        description="The sender's own words: why the message should be sent. Shown to the "
        "moderator beside the original and the translation.",
    )


class AppealOut(VersionedModel):
    """What the SENDER sees of their appeal. Nothing about who decided."""

    id: uuid.UUID
    message_id: uuid.UUID
    status: AppealStatus
    reason: str
    created_at: datetime
    resolved_at: datetime | None = Field(default=None, description="Null while it is open.")
    outcome_notice: str | None = Field(
        default=None,
        min_length=1,
        description="The answer, in the sender's own language. Null while it is open. "
        "Author-only, like `MessageOut.moderation_notice`.",
    )
    outcome_notice_language: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)


class AppealRecord(BaseModel):
    """One appeal as the console sees it. Not a wire payload of its own (a value nested in
    `AppealQueueItem` and `AppealResolveOut`)."""

    id: uuid.UUID
    message_id: uuid.UUID
    appellant_id: uuid.UUID
    appellant_display_name: str
    status: AppealStatus
    reason: str
    created_at: datetime
    resolved_at: datetime | None = None
    resolved_by: uuid.UUID | None = Field(
        default=None, description="The moderator who resolved it. Null while open."
    )
    resolution_note: str | None = Field(
        default=None,
        max_length=RESOLUTION_NOTE_MAX,
        description="The moderator's own words. Never shown to the sender.",
    )


class AppealQueueItem(BaseModel):
    """One appeal with the message it is about, so the moderator can decide without another
    call. `message.latest_event` is the hold or block being appealed (the appeal itself is not an
    event until it is resolved)."""

    appeal: AppealRecord
    message: ModerationQueueItem
    quarantine_until: datetime = Field(
        description="When the original is purged if the appeal has been resolved by then. While "
        "the appeal is open the original is kept regardless."
    )


class AppealQueueOut(VersionedModel):
    """Response body for `GET /moderation/appeals`, oldest first, cursor-paginated for the same
    reason as `ModerationQueueOut`."""

    items: list[AppealQueueItem]
    next_cursor: str | None = Field(
        default=None, description="Opaque. Absent when this is the last page."
    )


class AppealResolveIn(VersionedModel):
    """Request body for `POST /moderation/appeals/{appeal_id}/resolve`."""

    outcome: Literal["upheld", "overturned"]
    note: str | None = Field(
        default=None,
        max_length=RESOLUTION_NOTE_MAX,
        description="The moderator's own words, kept on the trail. Worth asking for when "
        "upholding.",
    )


class AppealResolveOut(VersionedModel):
    """Response body for a resolution: the appeal as it now stands, and the message's resulting
    status, so the console can update a row without re-fetching."""

    appeal: AppealRecord
    message_status: str = Field(
        description="The message's new `contracts.chat.common.MessageStatus` value."
    )
    notice_sent: bool = Field(
        description="Whether the sender has been told. False means the outcome stands but the "
        "sender has not been told yet: a state the console must surface (proposal §15)."
    )

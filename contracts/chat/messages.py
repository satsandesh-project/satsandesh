from datetime import datetime
from uuid import UUID

from pydantic import Field, model_validator

from contracts.chat.appeals import AppealStatus
from contracts.chat.common import (
    MediaRef,
    MessageKind,
    MessageStatus,
    TargetType,
    VersionedModel,
)
from contracts.chat.renderings import LANGUAGE_PATTERN, MAX_RENDERINGS_PER_MESSAGE, Rendering


class MessageIn(VersionedModel):
    """What a client sends to create a message. `id` is deliberately absent
    here — the server assigns it. See DECISIONS.md #2 for why `client_msg_id`
    is client-generated and `id` (on MessageOut/AckOut) is server-generated."""

    client_msg_id: UUID
    target_type: TargetType
    target_id: str
    kind: MessageKind
    text: str | None = None
    media_ref: MediaRef | None = None
    source_lang: str | None = None

    @model_validator(mode="after")
    def _require_payload_matching_kind(self) -> "MessageIn":
        if self.kind is MessageKind.TEXT and not self.text:
            raise ValueError("text is required when kind is 'text'")
        if self.kind is MessageKind.VOICE and self.media_ref is None:
            raise ValueError("media_ref is required when kind is 'voice'")
        return self


class MessageOut(VersionedModel):
    """What a client reads back — over HTTP sync or a `message.new` WS
    frame. `id` is the server-authoritative identifier; it is kept as an
    opaque string rather than constrained to UUID so the service layer can
    later pick a sortable id scheme (e.g. UUIDv7/ULID) without a contract
    change — see DECISIONS.md #3.

    `media_ref` (Week 6): a `kind: "voice"` message previously had no
    read-side representation of where its audio actually is — `MediaRef`
    only ever appeared on `MessageIn`. Closes OPEN_QUESTIONS.md #1. `None`
    for a text message; for a voice message, whatever `MediaRef` the storage
    layer resolved at write time (see DECISIONS.md #15) — not necessarily
    byte-identical to what the client uploaded, since a backend is free to
    transcode before storing.

    `renderings` (Week 7): what the pipeline made of this message for each
    language it was rendered into -- see contracts/chat/renderings.py and
    DECISIONS.md #16. Empty for a message nothing was rendered for (a text
    message to a receiver who shares its language, a message still moving
    through the pipeline, one held or blocked) and for any producer that
    predates the field, so an older payload without it still parses.
    At most one rendering per language.

    `transcript` / `transcript_language` (Week 7): a voice message's
    original-language text, as the pipeline's ASR heard it. `text` stays
    `None` for a voice message (it is the sender's typed text), so without
    this a receiver in the sender's own language got audio and nothing to
    read -- an accessibility gap for elders who find audio hard to follow.
    A separate field, not a source-language entry in `renderings`, so "a
    rendering is derived from the pivot" stays true (M1's answer on #83; see
    DECISIONS.md #17). Both or neither; voice messages only; set once the
    pipeline has transcribed it (a pending voice message has none yet)."""

    id: str
    author_id: str
    target_type: TargetType
    target_id: str
    kind: MessageKind
    text: str | None = None
    media_ref: MediaRef | None = None
    renderings: list[Rendering] = Field(default_factory=list, max_length=MAX_RENDERINGS_PER_MESSAGE)
    transcript: str | None = Field(default=None, min_length=1)
    transcript_language: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)
    moderation_notice: str | None = Field(
        default=None,
        min_length=1,
        description="Why this message was nudged, held or blocked, in the sender's own "
        "language. **Author-only**: null for every other reader, which the gateway "
        "enforces at serialisation — a receiver must never see it. On the durable record "
        "rather than only on a WS frame because an elder is routinely offline when a "
        "moderator acts, and a frame alone loses the notice precisely in the case that "
        "matters; this way they see it on the next sync. Null for an ALLOWed message. "
        "See contracts/chat/moderation.py and issue #65.",
    )
    moderation_notice_language: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)
    quarantine_until: datetime | None = Field(
        default=None,
        description="**Author-only.** For a held or blocked message: until when its original is "
        "kept, and so the last moment the sender can ask for a review (72 hours from the hold or "
        "block; see contracts/chat/appeals.py). Null for every other reader and for a message "
        "that is not held or blocked.",
    )
    appeal_status: AppealStatus | None = Field(
        default=None,
        description="**Author-only.** Where the sender's appeal stands; null when there is none, "
        'so a client shows "Ask a moderator to review" only when this is null and '
        "`quarantine_until` is in the future.",
    )
    created_at: datetime
    status: MessageStatus

    @model_validator(mode="after")
    def _one_rendering_per_language(self) -> "MessageOut":
        languages = [r.language for r in self.renderings]
        duplicates = sorted({lang for lang in languages if languages.count(lang) > 1})
        if duplicates:
            raise ValueError(f"duplicate rendering language(s): {duplicates}")
        if (self.transcript is None) != (self.transcript_language is None):
            raise ValueError("transcript and transcript_language must be set together")
        if self.transcript is not None and self.kind is not MessageKind.VOICE:
            raise ValueError("only a voice message has a transcript")
        return self


class AckOut(VersionedModel):
    """Synchronous reply to a `POST /messages` or a `message.send` WS frame.
    Carries both ids so the client can reconcile its optimistically-rendered
    local message (keyed by `client_msg_id`) with the server's authoritative
    `id` in one step."""

    client_msg_id: UUID
    id: str
    status: MessageStatus


class DeliveredIn(VersionedModel):
    """`data` for a `message.delivered` WS frame — the recipient confirming
    actual receipt of a `message.new`, not just that the server attempted a
    push. Works for both a DM's single recipient and a circle's N
    recipients (see app/ws.py's `_handle_message_delivered`) — the wire
    shape doesn't need to know which, since it's just "I confirm I have
    this message," and the two cases differ only in how the server
    aggregates and reports it back (see MessageStatusOut below)."""

    message_id: str


class MessageStatusOut(VersionedModel):
    """`data` for a `message.status` WS frame — pushed to the *sender's*
    connected devices when a message's status changes after the initial
    ack, so their UI can move off whatever it showed for the ack without
    polling.

    For a DM (a single, well-defined recipient): `status` transitions
    `sent` -> `delivered`, `delivered_count`/`member_count` stay unset.

    For a circle message (N recipients, no single "delivered" moment):
    `status` is NOT reused to mean "fully delivered" -- that would
    misrepresent a partial count as if everyone had it, and would also
    collide with `messages.status`'s existing, unrelated meaning (the
    sender-side pending/sent/cancelled undo-window lifecycle, unchanged
    by this). Instead `delivered_count`/`member_count` carry the real
    aggregate progress (e.g. "3/13"), pushed again each time a new
    member's confirmation arrives -- `status` stays whatever the
    message's actual lifecycle status already was."""

    id: str
    status: MessageStatus
    delivered_count: int | None = None
    member_count: int | None = None
    notice_text: str | None = Field(
        default=None,
        min_length=1,
        description="The live half of the sender notice: this frame already goes to the "
        "sender's own devices on a status change, so a status moving to `held` or "
        "`blocked` can carry the reason with it instead of making the client ask. The "
        "durable copy is `MessageOut.moderation_notice` — this frame is the immediate "
        "path, not the record, and is simply missed by a sender who is offline. Null for "
        "any status change that owes no notice.",
    )
    notice_language: str | None = Field(default=None, pattern=LANGUAGE_PATTERN)

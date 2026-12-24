"""The 72-hour quarantine's end (contracts/chat/appeals.py): the purge.

A held or blocked message keeps its original for 72 hours (`messages.quarantine_until`). Past that,
with no appeal open, this deletes the CONTENT and keeps the row: the text, the English pivot, the
transcript, the voice note's audio (bytes and `media_objects` row) and every rendering and its audio.
What stays is the message row (author, target, kind, status, times), marked `purged_at` and
soft-deleted so it leaves every list and the review queue, and the moderation trail, which holds no
message text, plus a SYSTEM event saying what happened and when. "Never a silent deletion" is kept
by that event and by the sender having been told, at the hold or block, that the message was not
sent and could be appealed.

An OPEN appeal stops the purge, for as long as it is open. A resolved appeal does not: an upheld
message is purged at `quarantine_until` (or at the next sweep if that has passed); an overturned
one is released and has no quarantine.

A held message is purged exactly like a blocked one. A hold that no moderator reached within 72 hours
is deleted: that was decided on purpose (the console shows the time left on every held item, so a
moderator can see what is about to go).
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, exists, select, update
from sqlalchemy.orm import Session

from app.db.base import SessionLocal
from app.db.models import Appeal, MediaObject, Message, MessageRendering
from app.db.moderation import latest_moderation_event, record_moderation_event
from app.media_storage import get_media_storage

logger = logging.getLogger(__name__)

_SYSTEM_POLICY_VERSION = "system@quarantine"


def find_quarantine_expired(session: Session, *, now: datetime, limit: int = 200) -> list[Message]:
    """Held or blocked messages past their quarantine, not yet purged, with no open appeal."""
    open_appeal = exists().where(Appeal.message_id == Message.id, Appeal.status == "open")
    return list(
        session.scalars(
            select(Message)
            .where(
                Message.status.in_(("held", "blocked")),
                Message.quarantine_until.is_not(None),
                Message.quarantine_until <= now,
                Message.purged_at.is_(None),
                ~open_appeal,
            )
            .order_by(Message.quarantine_until)
            .limit(limit)
        )
    )


def _purge_one(session: Session, message: Message, now: datetime) -> list[uuid.UUID]:
    """Delete one message's content and return the media ids whose BYTES the caller must remove
    after the commit (bytes after rows would leave a row pointing at nothing if the commit failed;
    rows first means the worst case is an orphaned file, which wastes disk and nothing else)."""
    renderings = session.execute(
        select(MessageRendering.audio_media_object_id).where(
            MessageRendering.message_id == message.id,
            MessageRendering.audio_media_object_id.is_not(None),
        )
    ).scalars()
    media_ids = set(renderings)
    if message.media_object_id is not None:
        media_ids.add(message.media_object_id)

    latest = latest_moderation_event(session, message.id)
    session.execute(delete(MessageRendering).where(MessageRendering.message_id == message.id))
    session.execute(
        update(Message)
        .where(Message.id == message.id)
        .values(
            text=None,
            pivot_text_en=None,
            transcript=None,
            transcript_language=None,
            original_media_ref=None,
            media_object_id=None,
            media_duration_ms=None,
            media_format=None,
            purged_at=now,
            deleted_at=now,
        )
    )
    if media_ids:
        session.execute(delete(MediaObject).where(MediaObject.id.in_(media_ids)))
    if latest is not None:
        record_moderation_event(
            session,
            message_id=message.id,
            actor_kind="system",
            label=latest.label,
            action=latest.action,
            rationale="The original was deleted: 72 hours passed with no appeal open.",
            policy_version=_SYSTEM_POLICY_VERSION,
        )
    return list(media_ids)


def purge_expired_quarantine(*, now: datetime | None = None, limit: int = 200) -> list[str]:
    """Purge every message whose quarantine has ended. Returns the purged message ids. One message
    per transaction, so one bad row cannot undo the others."""
    now = now or datetime.now(UTC)
    storage = get_media_storage()
    purged: list[str] = []
    with SessionLocal() as session:
        for message in find_quarantine_expired(session, now=now, limit=limit):
            message_id = str(message.id)
            try:
                media_ids = _purge_one(session, message, now)
                session.commit()
            except Exception:
                session.rollback()
                logger.exception("quarantine purge: message %s failed, will retry", message_id)
                continue
            for media_id in media_ids:
                try:
                    storage.delete(str(media_id))
                except Exception:
                    logger.exception("quarantine purge: could not delete file %s", media_id)
            logger.info("quarantine purge: deleted the original of message %s", message_id)
            purged.append(message_id)
    return purged

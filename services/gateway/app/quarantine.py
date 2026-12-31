"""The 72-hour quarantine's end (contracts/chat/appeals.py): the purge.

A held or blocked message keeps its original for 72 hours (`messages.quarantine_until`). Past that,
with no appeal open, this deletes the CONTENT and keeps the row: the text, the English pivot, the
transcript, the voice note's audio (bytes and `media_objects` row) and every rendering and its audio.
Audio that another message still carries is kept (the same upload is one row).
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

from sqlalchemy import delete, exists, select, union, update
from sqlalchemy.orm import Session

from app.db.base import SessionLocal
from app.db.events import EventText
from app.db.models import Appeal, MediaObject, Message, MessageRendering, ThoughtRendering
from app.db.moderation import latest_moderation_event, record_moderation_event
from app.db.pranams import Pranam
from app.db.satsang import SatsangReminderRendering
from app.db.satsang_captions import CaptionRendering
from app.db.satsang_questions import Question
from app.media_storage import get_media_storage

logger = logging.getLogger(__name__)

_SYSTEM_POLICY_VERSION = "system@quarantine"


def _has_open_appeal():
    return exists().where(Appeal.message_id == Message.id, Appeal.status == "open")


def _purgeable(now: datetime) -> tuple:
    """What makes a message's content due for deletion. Used to find candidates AND, again, inside
    the transaction that deletes one, because the world moves between the two."""
    return (
        Message.status.in_(("held", "blocked")),
        Message.quarantine_until.is_not(None),
        Message.quarantine_until <= now,
        Message.purged_at.is_(None),
    )


def find_quarantine_expired(session: Session, *, now: datetime, limit: int = 200) -> list[Message]:
    """Held or blocked messages past their quarantine, not yet purged, with no open appeal."""
    return list(
        session.scalars(
            select(Message)
            .where(*_purgeable(now), ~_has_open_appeal())
            .order_by(Message.quarantine_until)
            .limit(limit)
        )
    )


def _lock_if_still_due(session: Session, message_id: uuid.UUID, now: datetime) -> Message | None:
    """Lock the message row and check again that it is still due; None leaves it alone.

    A moderator may have released it, or its author appealed, since it was found. The row lock
    stops both until this transaction ends: a release or an appeal that is already under way holds
    the row, so it is skipped now and looked at again at the next sweep. The open-appeal question is
    asked AFTER the lock, in its own statement, so it sees an appeal committed a moment ago."""
    message = session.scalars(
        select(Message)
        .where(Message.id == message_id, *_purgeable(now))
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if message is None:
        return None
    if session.scalar(
        select(exists().where(Appeal.message_id == message_id, Appeal.status == "open"))
    ):
        return None
    return message


# Every column that points at a media row. tests/test_appeals.py fails when a new one is missing:
# the purge would delete audio that the new table still uses.
MEDIA_USES = (
    Message.media_object_id,
    MessageRendering.audio_media_object_id,
    ThoughtRendering.audio_media_object_id,
    SatsangReminderRendering.audio_media_object_id,
    Question.media_object_id,
    EventText.audio_media_object_id,
    CaptionRendering.audio_media_object_id,
    Pranam.media_object_id,
)


def _delete_unused_media(session: Session, media_ids: set[uuid.UUID]) -> list[uuid.UUID]:
    """Delete the rows of the media nothing else carries, and return their ids.

    An upload is one row per author and content, so the same recording (or the same synthesised
    audio) can be on other messages too; those keep it. An undone or deleted message does not
    count: nobody can hear it there."""
    if not media_ids:
        return []
    # Lock first: a message or rendering being written against one of these rows holds it, so this
    # waits, and the question below sees what it committed.
    session.execute(
        select(MediaObject.id)
        .where(MediaObject.id.in_(media_ids))
        .order_by(MediaObject.id)
        .with_for_update()
    )
    live = (Message.deleted_at.is_(None), Message.status != "cancelled")
    uses = []
    for column in MEDIA_USES:
        use = select(column).where(column.in_(media_ids))
        if column.class_ is Message:
            use = use.where(*live)
        elif column.class_ is MessageRendering:
            use = use.join(Message, Message.id == MessageRendering.message_id).where(*live)
        uses.append(use)
    unused = media_ids - set(session.execute(union(*uses)).scalars())
    if unused:
        session.execute(delete(MediaObject).where(MediaObject.id.in_(unused)))
    return list(unused)


def _purge_one(session: Session, message: Message, now: datetime) -> list[uuid.UUID]:
    """Delete one message's content and return the media ids whose BYTES the caller must remove
    after the commit (bytes after rows would leave a row pointing at nothing if the commit failed;
    rows first means the worst case is an orphaned file, which wastes disk and nothing else). The
    caller holds the row's lock (`_lock_if_still_due`)."""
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
    removed = _delete_unused_media(session, media_ids)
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
    return removed


def purge_expired_quarantine(*, now: datetime | None = None, limit: int = 200) -> list[str]:
    """Purge every message whose quarantine has ended. Returns the purged message ids. One message
    per transaction, so one bad row cannot undo the others."""
    now = now or datetime.now(UTC)
    storage = get_media_storage()
    purged: list[str] = []
    with SessionLocal() as session:
        due = [message.id for message in find_quarantine_expired(session, now=now, limit=limit)]
        for candidate in due:
            message_id = str(candidate)
            try:
                message = _lock_if_still_due(session, candidate, now)
                if message is None:
                    session.rollback()
                    continue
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

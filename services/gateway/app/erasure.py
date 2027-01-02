"""Erasing a person (contracts/chat/mydata.py): what an admin's approval does.

The rules are in the contract's docstring and come from `docs/security-checklist.md` B5: the account
is closed, what the person wrote or said is deleted, the audit log is kept but no longer names them.
This module is the one place that does it, so the list of what a person's data IS lives in one file
and a test can hold it to the schema (tests/test_erasure.py fails when a table that points at
`users` is in neither list below).

**One transaction, then the files.** Every row change is made in the caller's transaction, so it all
happens or none of it does. The audio FILES are removed by the caller after the commit (the same
order `app/quarantine.py` uses): rows first means the worst case is an orphaned file, which wastes
disk and exposes nothing that a row still points to; the other order could leave a row pointing at
nothing.

**What is deleted**
- every message the person SENT: its text, English pivot, transcript, voice note (file and row) and
  every rendering of it with its audio. The message row stays as a deleted stub (who, to whom, when)
  so threads, counts and the moderation trail still hold; `purged_at` says why it is empty;
- the same for the satsang questions they asked (the row is the satsang's record);
- their appeals that still wait are closed (upheld, by the admin who approved): there is nothing
  left to decide, and the message must never be delivered;
- their pranams: the rows, the words made from them and the trail of events about them;
- their bhajan suggestions, the words of their appeals, their push subscriptions, invites, sign-in
  claim, circle memberships and Thought for the Day deliveries;
- their name and photo (the name becomes `ERASED_DISPLAY_NAME`), and `users.erased_at` is set, which
  makes app/auth.py refuse their token from the next request.

**What is kept**: messages other people sent TO them (the senders' own words), the moderation trail
(it holds no message text), and the admin audit log. The audit log is append-only, and an UPDATE is
refused even inside the purge window the trigger allows, so a row that names the person is deleted
and written again with the same id and time and the name replaced, inside that window, which is
closed again straight after (`SELECT set_config(..., 'off', true)`). `_pseudonymise_audit` is the
only code in the application that rewrites the audit log.

**What is still in flight.** A message can be in the pipeline while its author is erased. The
pipeline's writes take `app/db/renderings.py::hold_if_live` or check `purged_at`, so nothing is
written back afterwards; and the person's open WebSockets are closed by the route (app/mydata.py).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime

from contracts.chat.mydata import ERASED_DISPLAY_NAME, ErasureImpact, ErasureReport
from sqlalchemy import and_, case, delete, exists, func, or_, select, text, update
from sqlalchemy.orm import Session

from app.db.admin_actions import AdminAction
from app.db.claims import MemberClaim
from app.db.karaoke import KaraokeSuggestion
from app.db.models import (
    Appeal,
    Consent,
    Invite,
    MediaObject,
    Membership,
    Message,
    MessageRendering,
    PushSubscription,
    ThoughtDelivery,
    ThoughtRendering,
)
from app.db.models import User as DbUser
from app.db.pranams import Pranam, PranamEvent
from app.db.satsang import SatsangReminderRendering
from app.db.satsang_questions import Question
from app.media_storage import get_media_storage

logger = logging.getLogger(__name__)

# What a person's appeal says after erasure: the column cannot be empty.
REMOVED_TEXT = "[removed]"

# Tables whose rows are DELETED or EMPTIED for the person. `tests/test_erasure.py` compares both
# lists with every foreign key to `users.id` in the schema.
ERASED_TABLES = frozenset(
    {
        "messages",  # author_id: content emptied, row kept as a stub
        "media_objects",  # author_id: deleted
        "questions",  # asker_id: content emptied, row kept
        "karaoke_suggestions",  # suggested_by: deleted
        "pranams",  # author_id: deleted, with their words and events (decided_by: a moderator)
        "appeals",  # appellant_id: reason replaced
        "push_subscriptions",
        "invites",  # invited_by
        "member_claims",
        "memberships",
        "thought_deliveries",
        "consents",  # the agreements: deleted with the person
    }
)
# Tables that keep a row which points at the person, and why. The row names no one once the user
# row's name is gone: it holds the id only.
KEPT_TABLES = {
    "admin_actions": "the audit log, pseudonymised (target names replaced)",
    "moderation_events": "the moderation trail: no message text, and the actor is a moderator",
    "pranam_events": "actor_id: a moderator's decision on somebody else's pranam",
    "circles": "created_by: the circle belongs to the organisation",
    "conversations": "user_a/user_b: the other person's thread",
    "message_deliveries": "delivery state of messages other people sent",
    "sessions": "a satsang is the organisation's record (speaker, created_by)",
    "karaoke_songs": "created_by: an admin's upload",
    "karaoke_sessions": "created_by: an admin's session",
    "exemplars": "added_by: an admin's training example (no person's text)",
    "thoughts": "created_by: an admin's Thought for the Day",
    "erasure_requests": "the request is the record of the erasure; its reason is cleared",
}


class CannotErase(Exception):
    """The person cannot be erased yet (an admin or a moderator: take the role away first)."""


def _own_messages(user_id: uuid.UUID):
    return Message.author_id == user_id


_HAS_CONTENT = or_(
    Message.text.is_not(None),
    Message.pivot_text_en.is_not(None),
    Message.transcript.is_not(None),
    Message.original_media_ref.is_not(None),
    Message.media_object_id.is_not(None),
)


def impact(session: Session, user_id: uuid.UUID) -> ErasureImpact:
    """What approving would delete, counted now. Counts only: the console never reads the
    person's messages to decide."""
    messages = session.scalar(
        select(func.count()).select_from(Message).where(_own_messages(user_id), _HAS_CONTENT)
    )
    voice_notes = session.scalar(
        select(func.count())
        .select_from(Message)
        .where(_own_messages(user_id), Message.kind == "voice", _HAS_CONTENT)
    )
    questions = session.scalar(
        select(func.count()).select_from(Question).where(Question.asker_id == user_id)
    )
    suggestions = session.scalar(
        select(func.count())
        .select_from(KaraokeSuggestion)
        .where(KaraokeSuggestion.suggested_by == user_id)
    )
    circles = session.scalar(
        select(func.count()).select_from(Membership).where(Membership.user_id == user_id)
    )
    return ErasureImpact(
        messages=messages or 0,
        voice_notes=voice_notes or 0,
        questions=questions or 0,
        suggestions=suggestions or 0,
        circles=circles or 0,
    )


def _pseudonymise_audit(session: Session, user_id: uuid.UUID) -> int:
    """Rewrite the audit rows whose details name the person. The table refuses UPDATE, so each is
    deleted and written again (same id, same time) inside the trigger's purge window."""
    rows = list(
        session.scalars(
            select(AdminAction).where(
                AdminAction.target_type == "user",
                AdminAction.target_id == user_id,
                AdminAction.details.has_key("name"),  # noqa: W601 - JSONB operator
            )
        )
    )
    if not rows:
        return 0
    kept = [
        {
            "id": row.id,
            "admin_id": row.admin_id,
            "action": row.action,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "details": {**row.details, "name": ERASED_DISPLAY_NAME},
            "created_at": row.created_at,
        }
        for row in rows
    ]
    session.execute(text("SELECT set_config('app.allow_audit_purge', 'on', true)"))
    try:
        session.execute(delete(AdminAction).where(AdminAction.id.in_([r["id"] for r in kept])))
        for values in kept:
            session.add(AdminAction(**values))
        session.flush()
    finally:
        session.execute(text("SELECT set_config('app.allow_audit_purge', 'off', true)"))
    return len(kept)


def _delete_pranams(session: Session, user_id: uuid.UUID) -> None:
    """The person's pranams and everything about them. They are locked first, so a job or a
    moderator working on one cannot add an event in between. The event trail is append-only, so its
    rows go inside the trigger's purge window, which is closed again straight after."""
    theirs = list(
        session.scalars(select(Pranam.id).where(Pranam.author_id == user_id).with_for_update())
    )
    if not theirs:
        return
    session.execute(text("SELECT set_config('app.allow_audit_purge', 'on', true)"))
    try:
        session.execute(delete(PranamEvent).where(PranamEvent.pranam_id.in_(theirs)))
    finally:
        session.execute(text("SELECT set_config('app.allow_audit_purge', 'off', true)"))
    session.execute(delete(Pranam).where(Pranam.id.in_(theirs)))  # their words go with them


def erase_user(
    session: Session, user_id: uuid.UUID, *, by: uuid.UUID, now: datetime
) -> tuple[ErasureReport, list[uuid.UUID]]:
    """Do everything in the module docstring that is a row change, in the caller's transaction.

    `by` is the admin approving. Returns the report and the media ids whose FILES the caller must
    delete after the commit. The caller has already checked that the person is not an admin or a
    moderator (`CannotErase`)."""
    user = session.get(DbUser, user_id, with_for_update=True)
    if user is None or user.erased_at is not None:
        raise CannotErase("There is nobody to erase")
    if user.role in ("admin", "moderator"):
        raise CannotErase("Take the person's role away first, then erase them")

    # --- messages and their audio ---------------------------------------------------------
    message_ids = select(Message.id).where(_own_messages(user_id))
    erased_messages = (
        session.scalar(
            select(func.count()).select_from(Message).where(_own_messages(user_id), _HAS_CONTENT)
        )
        or 0
    )
    session.execute(delete(MessageRendering).where(MessageRendering.message_id.in_(message_ids)))
    session.execute(
        update(Message)
        .where(_own_messages(user_id))
        .values(
            text=None,
            pivot_text_en=None,
            transcript=None,
            transcript_language=None,
            original_media_ref=None,
            media_object_id=None,
            media_duration_ms=None,
            media_format=None,
            purged_at=func.coalesce(Message.purged_at, now),
            deleted_at=func.coalesce(Message.deleted_at, now),
        )
    )

    # --- satsang questions -----------------------------------------------------------------
    # The schema has rules a plain NULL would break (a typed question IS its text; a queued or
    # answered one has a speaker's text), so the words are replaced, not blanked, and a question
    # still waiting is withdrawn so it leaves the speaker's queue.
    waiting = Question.status.in_(("received", "queued"))
    questions = session.execute(
        update(Question)
        .where(Question.asker_id == user_id)
        .values(
            text=case((Question.kind == "text", REMOVED_TEXT), else_=None),
            pivot_text_en=None,
            speaker_text=case((Question.speaker_text.is_not(None), REMOVED_TEXT), else_=None),
            source_language=None,
            media_object_id=None,
            status=case((waiting, "withdrawn"), else_=Question.status),
            queued_at=case((waiting, None), else_=Question.queued_at),
            # the database's clock, not ours: the schema requires closed_at >= created_at, and a
            # web server's clock a little behind the database's would break it
            closed_at=case((waiting, func.now()), else_=Question.closed_at),
        )
    ).rowcount

    # --- the person's own small records ----------------------------------------------------
    _delete_pranams(session, user_id)
    suggestions = session.execute(
        delete(KaraokeSuggestion).where(KaraokeSuggestion.suggested_by == user_id)
    ).rowcount
    appeals = session.execute(
        update(Appeal)
        .where(Appeal.appellant_id == user_id)
        .values(reason=REMOVED_TEXT, outcome_notice=None, outcome_notice_language=None)
    ).rowcount
    session.execute(
        update(Appeal)
        .where(Appeal.appellant_id == user_id, Appeal.status == "open")
        .values(
            status="upheld",
            resolved_by=by,
            resolved_at=func.now(),
            resolution_note="Closed: the sender's data was erased",
        )
    )
    memberships = session.execute(delete(Membership).where(Membership.user_id == user_id)).rowcount
    session.execute(delete(PushSubscription).where(PushSubscription.user_id == user_id))
    session.execute(delete(Invite).where(Invite.invited_by == user_id))
    session.execute(delete(MemberClaim).where(MemberClaim.user_id == user_id))
    session.execute(delete(ThoughtDelivery).where(ThoughtDelivery.user_id == user_id))
    session.execute(delete(Consent).where(Consent.user_id == user_id))

    # --- audio: rows now, files after the commit ---------------------------------------------
    still_used = or_(
        exists().where(ThoughtRendering.audio_media_object_id == MediaObject.id),
        exists().where(SatsangReminderRendering.audio_media_object_id == MediaObject.id),
    )
    media_ids = list(
        session.scalars(
            select(MediaObject.id).where(and_(MediaObject.author_id == user_id, ~still_used))
        )
    )
    if media_ids:
        session.execute(delete(MediaObject).where(MediaObject.id.in_(media_ids)))

    # --- the audit log, and finally the person ---------------------------------------------
    audit_rows = _pseudonymise_audit(session, user_id)
    user.name = ERASED_DISPLAY_NAME
    user.photo = None
    user.timezone = None
    user.quiet_hours_start = None
    user.quiet_hours_end = None
    user.erased_at = now
    session.flush()

    report = ErasureReport(
        messages_erased=erased_messages,
        media_files_deleted=len(media_ids),
        questions_erased=questions,
        suggestions_deleted=suggestions,
        appeals_erased=appeals,
        memberships_removed=memberships,
        audit_rows_pseudonymised=audit_rows,
    )
    return report, media_ids


def delete_files(media_ids: list[uuid.UUID]) -> int:
    """Remove the audio files after the transaction committed. A failure is logged and does not
    undo the erasure: the rows are gone, so an orphaned file is only wasted disk, and the log line
    names it for a sweep. Returns how many were removed."""
    storage = get_media_storage()
    removed = 0
    for media_id in media_ids:
        try:
            storage.delete(str(media_id))
            removed += 1
        except Exception:
            logger.exception("erasure: could not delete file %s", media_id)
    return removed

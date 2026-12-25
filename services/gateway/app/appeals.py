"""Appeals (contracts/chat/appeals.py, issue: Week 13 of M1's plan).

    POST /messages/{id}/appeal                 the sender, once per message
    GET  /messages/{id}/appeal                 the sender's own
    GET  /moderation/appeals                   a moderator or admin
    POST /moderation/appeals/{id}/resolve      a moderator or admin

A message that is held or blocked is quarantined for 72 hours (`messages.quarantine_until`, set in
`set_message_status`, the one place a message becomes held or blocked). Inside that time its author
may ask a human to look again, once. An open appeal keeps the original until a moderator resolves it
(app/quarantine.py purges the rest). What this module guarantees:

- only the AUTHOR appeals or reads their appeal; anyone else gets the same 404 as for a message that
  does not exist, so the route does not say which messages exist;
- only a `held` or `blocked` message still inside its quarantine (409 otherwise), once per message
  (the unique constraint decides, so two taps at once make one appeal);
- resolving is a moderator's or admin's, by the DATABASE role as for the review queue, and only
  while the appeal is open: the claim is a WHERE on `status = 'open'`, so of two moderators acting
  at once exactly one wins;
- `overturned` releases the message exactly as a release does (status `sent`, `message.new` to
  everyone who should have it, a push to anyone offline); `upheld` leaves it as it was and the
  72 hours keep running (a held or blocked message is not made held or blocked again);
- every resolution appends an event to the message's moderation trail (who, and the note), and the
  sender is told in their own language on the durable record (`AppealOut.outcome_notice`, and for an
  upheld appeal also the message's own notice) and on the live status frame. The moderator and the
  note are never in anything the sender can read.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from contracts.chat.appeals import (
    AppealCreate,
    AppealOut,
    AppealQueueItem,
    AppealQueueOut,
    AppealRecord,
    AppealResolveIn,
    AppealResolveOut,
    AppealStatus,
)
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.appeal_notices import outcome_notice
from app.auth import get_current_user
from app.cursors import decode_cursor, encode_cursor
from app.db.appeals import (
    create_appeal,
    get_appeal,
    get_appeal_for_message,
    list_appeals,
    resolve_appeal,
)
from app.db.base import get_db
from app.db.models import Appeal, Message
from app.db.models import User as DbUser
from app.db.moderation import latest_moderation_event, record_moderation_event
from app.db.repository import get_message_by_id, set_message_status
from app.messages import _parse_uuid
from app.models import User
from app.moderation import OWN_APPEAL, announce_release, require_moderator, to_queue_item

router = APIRouter(tags=["appeals"])
console_router = APIRouter(prefix="/moderation/appeals", tags=["appeals"])


def _out(appeal: Appeal) -> AppealOut:
    return AppealOut(
        id=appeal.id,
        message_id=appeal.message_id,
        status=AppealStatus(appeal.status),
        reason=appeal.reason,
        created_at=appeal.created_at,
        resolved_at=appeal.resolved_at,
        outcome_notice=appeal.outcome_notice,
        outcome_notice_language=appeal.outcome_notice_language,
    )


def _record(appeal: Appeal, appellant_name: str) -> AppealRecord:
    return AppealRecord(
        id=appeal.id,
        message_id=appeal.message_id,
        appellant_id=appeal.appellant_id,
        appellant_display_name=appellant_name,
        status=AppealStatus(appeal.status),
        reason=appeal.reason,
        created_at=appeal.created_at,
        resolved_at=appeal.resolved_at,
        resolved_by=appeal.resolved_by,
        resolution_note=appeal.resolution_note,
    )


def _lock_message(db: Session, message_id: uuid.UUID) -> Message | None:
    """The message as it is NOW, its row locked until this transaction ends, so the purge
    (app/quarantine.py) cannot delete its content between our checks and our write."""
    return db.scalars(
        select(Message)
        .where(Message.id == message_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()


def _own_message(db: Session, message_id: str, user: User) -> Message:
    """The caller's own message, or 404: someone else's message is indistinguishable from one that
    does not exist. A purged message is still theirs (their appeal record stays readable)."""
    message_uuid = _parse_uuid(message_id, field="message_id")
    try:
        caller = uuid.UUID(user.id)
    except ValueError:  # a non-UUID stub identity has no messages
        raise HTTPException(status_code=404, detail="Message not found") from None
    message = get_message_by_id(db, message_uuid)
    if message is None or message.author_id != caller:
        raise HTTPException(status_code=404, detail="Message not found")
    return message


@router.post("/messages/{message_id}/appeal", response_model=AppealOut, status_code=201)
def appeal_message(
    message_id: str,
    body: AppealCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AppealOut:
    message = _lock_message(db, _own_message(db, message_id, user).id)
    if message is None:
        raise HTTPException(status_code=404, detail="Message not found")
    if message.purged_at is not None or message.deleted_at is not None:
        raise HTTPException(status_code=409, detail="The 72 hours for an appeal have passed")
    if message.status not in ("held", "blocked") or message.quarantine_until is None:
        raise HTTPException(
            status_code=409, detail="Only a held or blocked message can be appealed"
        )
    if message.quarantine_until <= datetime.now(UTC):
        raise HTTPException(status_code=409, detail="The 72 hours for an appeal have passed")
    try:
        appeal = create_appeal(
            db, message_id=message.id, appellant_id=message.author_id, reason=body.reason
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="This message has already been appealed"
        ) from None
    db.refresh(appeal)
    return _out(appeal)


@router.get("/messages/{message_id}/appeal", response_model=AppealOut)
def read_appeal(
    message_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> AppealOut:
    message = _own_message(db, message_id, user)
    appeal = get_appeal_for_message(db, message.id)
    if appeal is None:
        raise HTTPException(status_code=404, detail="No appeal for this message")
    return _out(appeal)


@console_router.get("", response_model=AppealQueueOut)
def appeal_queue(
    status: AppealStatus = AppealStatus.OPEN,
    cursor: str | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    _moderator: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> AppealQueueOut:
    after = decode_cursor(cursor) if cursor is not None else None
    rows = list_appeals(db, status=status.value, after_id=after, limit=limit + 1)
    page = rows[:limit]
    items = [
        AppealQueueItem(
            appeal=_record(appeal, author.name),
            message=to_queue_item(message, author, latest, count),
            quarantine_until=message.quarantine_until or appeal.created_at,
        )
        for appeal, message, author, latest, count in page
    ]
    next_cursor = encode_cursor(page[-1][0].id) if len(rows) > limit else None
    return AppealQueueOut(items=items, next_cursor=next_cursor)


@console_router.post("/{appeal_id}/resolve", response_model=AppealResolveOut)
async def resolve(
    appeal_id: str,
    body: AppealResolveIn,
    moderator: DbUser = Depends(require_moderator),
    db: Session = Depends(get_db),
) -> AppealResolveOut:
    appeal = get_appeal(db, _parse_uuid(appeal_id, field="appeal_id"))
    if appeal is None:
        raise HTTPException(status_code=404, detail="Appeal not found")
    if appeal.appellant_id == moderator.id:
        raise HTTPException(status_code=403, detail=OWN_APPEAL)
    if appeal.status != "open":
        raise HTTPException(status_code=409, detail="This appeal has already been resolved")
    # Message before appeal, the same order everywhere, so two writers cannot deadlock.
    message = _lock_message(db, appeal.message_id)
    latest = latest_moderation_event(db, appeal.message_id) if message is not None else None
    if message is None or latest is None:
        raise HTTPException(status_code=409, detail="Message has no moderation history to review")
    if message.purged_at is not None or message.deleted_at is not None:
        raise HTTPException(
            status_code=409, detail="The message's content was deleted; there is nothing to decide"
        )
    if message.status not in ("held", "blocked"):
        raise HTTPException(
            status_code=409, detail=f"Message is {message.status!r}; there is nothing to decide"
        )

    overturned = body.outcome == "overturned"
    appellant = db.get(DbUser, appeal.appellant_id)
    text, language = outcome_notice(body.outcome, appellant.preferred_language)
    # The appeal is the claim: of two moderators at once exactly one gets past this line.
    if not resolve_appeal(
        db,
        appeal.id,
        status=body.outcome,
        resolved_by=moderator.id,
        note=body.note,
        outcome_notice=text,
        outcome_notice_language=language,
    ):
        db.rollback()
        raise HTTPException(status_code=409, detail="This appeal has already been resolved")
    if overturned and not set_message_status(
        db, message.id, new_status="sent", expected=message.status
    ):
        db.rollback()
        raise HTTPException(status_code=409, detail="The message was decided by someone else")
    record_moderation_event(
        db,
        message_id=message.id,
        actor_kind="moderator",
        actor_id=moderator.id,
        label=latest.label,
        action="ALLOW" if overturned else latest.action,
        rationale=f"Appeal {body.outcome} by a moderator.",
        note=body.note,
        # What the sender was told is on the trail only when the message stays held or blocked:
        # it is then the message's own notice, until it is released.
        notice_text=None if overturned else text,
        notice_language=None if overturned else language,
        policy_version=latest.policy_version,
    )
    db.commit()
    db.refresh(message)
    db.refresh(appeal)

    from app.pipeline import build_status_frame
    from app.ws import manager

    if overturned:
        await announce_release(db, message)
    built = build_status_frame(db, message.id, message.status)
    if built is not None:
        author_id, frame = built
        await manager.broadcast([str(author_id)], frame)
    return AppealResolveOut(
        appeal=_record(appeal, appellant.name), message_status=message.status, notice_sent=True
    )

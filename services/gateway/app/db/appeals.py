"""Appeals (`appeals` table): plain functions over a Session, the caller owns commit/rollback."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.models import Appeal, Message, ModerationEvent, User


def get_appeal(session: Session, appeal_id: uuid.UUID) -> Appeal | None:
    return session.get(Appeal, appeal_id)


def get_appeal_for_message(session: Session, message_id: uuid.UUID) -> Appeal | None:
    return session.scalars(select(Appeal).where(Appeal.message_id == message_id)).first()


def create_appeal(
    session: Session, *, message_id: uuid.UUID, appellant_id: uuid.UUID, reason: str
) -> Appeal:
    """Flushes, so a second appeal for the same message raises IntegrityError here (the unique
    constraint is the rule, whatever the first appeal's outcome)."""
    appeal = Appeal(message_id=message_id, appellant_id=appellant_id, reason=reason)
    session.add(appeal)
    session.flush()
    return appeal


def resolve_appeal(
    session: Session,
    appeal_id: uuid.UUID,
    *,
    status: str,
    resolved_by: uuid.UUID,
    note: str | None,
    outcome_notice: str | None,
    outcome_notice_language: str | None,
    now: datetime | None = None,
) -> bool:
    """Close an OPEN appeal. A WHERE on `status = 'open'` is the claim: of two moderators acting at
    once exactly one gets True; the other gets False and must not act."""
    result = session.execute(
        update(Appeal)
        .where(Appeal.id == appeal_id, Appeal.status == "open")
        .values(
            status=status,
            resolved_at=now or func.now(),
            resolved_by=resolved_by,
            resolution_note=note,
            outcome_notice=outcome_notice,
            outcome_notice_language=outcome_notice_language,
        )
    )
    session.flush()
    return result.rowcount > 0


def list_appeals(
    session: Session, *, status: str, after_id: uuid.UUID | None, limit: int
) -> list[tuple[Appeal, Message, User, ModerationEvent, int]]:
    """Appeals in `status`, oldest first, each with its message, the message's author, the message's
    LATEST moderation event and its event count. Keyset-paged on the appeal id (a UUIDv7), for the
    reason the moderation queue is."""
    ranked = select(
        ModerationEvent.id.label("event_id"),
        ModerationEvent.message_id.label("message_id"),
        func.row_number()
        .over(
            partition_by=ModerationEvent.message_id,
            order_by=(ModerationEvent.created_at.desc(), ModerationEvent.id.desc()),
        )
        .label("rn"),
        func.count().over(partition_by=ModerationEvent.message_id).label("n"),
    ).subquery()
    stmt = (
        select(Appeal, Message, User, ModerationEvent, ranked.c.n)
        .join(Message, Message.id == Appeal.message_id)
        .join(User, User.id == Message.author_id)
        .join(ranked, (ranked.c.message_id == Message.id) & (ranked.c.rn == 1))
        .join(ModerationEvent, ModerationEvent.id == ranked.c.event_id)
        .where(Appeal.status == status)
    )
    if after_id is not None:
        stmt = stmt.where(Appeal.id > after_id)
    rows = session.execute(stmt.order_by(Appeal.id).limit(limit)).all()
    return [(r[0], r[1], r[2], r[3], r[4]) for r in rows]


def appeal_info_for_author(
    session: Session, messages: list[Message], viewer_id: uuid.UUID
) -> dict[str, tuple[datetime | None, str | None]]:
    """`{message id: (quarantine_until, appeal status)}` for the messages `viewer_id` WROTE and that
    are held or blocked or have an appeal. Author-only, enforced here like `notices_for_author`,
    so a caller cannot forget it."""
    mine = [m for m in messages if m.author_id == viewer_id]
    if not mine:
        return {}
    statuses = dict(
        session.execute(
            select(Appeal.message_id, Appeal.status).where(
                Appeal.message_id.in_([m.id for m in mine])
            )
        ).all()
    )
    info: dict[str, tuple[datetime | None, str | None]] = {}
    for message in mine:
        until = message.quarantine_until if message.status in ("held", "blocked") else None
        appeal = statuses.get(message.id)
        if until is not None or appeal is not None:
            info[str(message.id)] = (until, appeal)
    return info

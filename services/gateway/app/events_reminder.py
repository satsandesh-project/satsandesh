"""The calendar's reminder: one push for an event, at the time the admin approved it for.

There is no clock or sweep loop here. Publishing queues one `event_reminder` job with
`next_attempt_at` set to the reminder's time (the same idea as app/satsang_reminder.py), and the
handler trusts the event as it is when the job runs, not as it was when it was published: a draft, a
cancelled or already reminded event, or one whose time has moved later, gets nothing.

**Window.** From the reminder's time to the midnight ending that day in India, never after the event.
A gateway that was down and comes back the next morning sends nothing ("tomorrow" would be false): it
logs the miss and leaves `reminded_at` empty, which is what "missed" means.

**Who**, decided when it is sent: everyone with a push subscription, or the circle's members who have
one. Quiet hours a person chose themselves silence it; the app's default window does not.

**Once.** One transaction writes a delivery row per person and `reminded_at`. Each person is then
marked delivered and committed before their push, so a crash can lose that one notice and never sends
two. Push retries are counted in the row the same way (the queue re-runs a dead worker's job).

**Batches** of `BATCH_SIZE`, one job each: one worker runs every job, and a voice message queued
meanwhile runs before the next batch.

Nothing is rendered here: only what the admin approved is sent, and a language with no words gets the
English sentence.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from contracts.chat.events import reminder_window_closes_at
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import events as store
from app.db.events import Event, EventDelivery
from app.db.models import Membership, PushSubscription
from app.db.models import User as DbUser
from app.db.repository import enqueue_job
from app.jobs import PermanentJobError
from app.push import is_quiet_hours, send_push

logger = logging.getLogger(__name__)

REMINDER_JOB = "event_reminder"
BATCH_JOB = "event_reminder_batch"
RETRY_JOB = "event_push_retry"
BATCH_SIZE = 25
PUSH_RETRY_DELAYS_S = (60, 300, 900)


def _now() -> datetime:
    return datetime.now(UTC)


def _closes(event: Event) -> datetime:
    return reminder_window_closes_at(event.reminder_due_at, event.date)


def _enqueue(db: Session, job_type: str, payload: dict, when: datetime | None = None) -> None:
    enqueue_job(
        db,
        job_type=job_type,
        payload=payload,
        max_attempts=get_settings().JOB_MAX_ATTEMPTS,
        next_attempt_at=when,
    )


def enqueue_reminder(db: Session, event: Event) -> None:
    """Called inside the transaction that publishes, so neither is saved without the other."""
    _enqueue(db, REMINDER_JOB, {"event_id": str(event.id)}, event.reminder_due_at)


def _id(payload: dict, key: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(payload[key]))
    except (KeyError, ValueError) as exc:
        raise PermanentJobError(f"the job needs {key}: {payload!r}") from exc


def _sendable(event: Event | None) -> bool:
    return event is not None and event.status == "published" and _now() < _closes(event)


def _is_member(db: Session, event: Event, user_id: uuid.UUID) -> bool:
    if event.circle_id is None:
        return True
    return db.get(Membership, (event.circle_id, user_id), populate_existing=True) is not None


def _wants(db: Session, event: Event, user: DbUser | None) -> bool:
    """Still in the event's circle, and not inside quiet hours they set themselves."""
    if user is None or not _is_member(db, event, user.id):
        return False
    if user.quiet_hours_start is None and user.quiet_hours_end is None:
        return True
    return not is_quiet_hours(
        timezone=user.timezone,
        quiet_hours_start=user.quiet_hours_start,
        quiet_hours_end=user.quiet_hours_end,
        now=_now(),
    )


def _message(db: Session, event: Event, user: DbUser) -> dict:
    texts = store.texts(db, event.id)
    language = store.reader_language(user.preferred_language)
    return {
        "title": texts[language].title or texts["en"].title,
        "body": store.words_for(texts, language).text,
        "data": {"url": f"/calendar/{event.id}"},
        "ttl": max(1, int((_closes(event) - _now()).total_seconds())),
    }


# --- the reminder's own job ----------------------------------------------------------------------


def handle_event_reminder(session: Session, payload: dict) -> None:
    """Decide whether it is time, and write down who is to be told. The worker commits."""
    event = store.get_event(session, _id(payload, "event_id"), lock=True)
    if event is None or event.status != "published" or event.reminded_at is not None:
        return
    now = _now()
    if now < event.reminder_due_at:
        return  # moved later: publishing again queued a job for the new time
    if now >= _closes(event):
        logger.warning(
            "event reminder missed: event_id=%s was due %s and its window has closed; nothing sent",
            event.id,
            event.reminder_due_at.isoformat(),
        )
        return
    people = select(PushSubscription.user_id).distinct()
    if event.circle_id is not None:
        people = people.join(Membership, Membership.user_id == PushSubscription.user_id).where(
            Membership.circle_id == event.circle_id
        )
    user_ids = session.scalars(people).all()
    session.add_all(EventDelivery(event_id=event.id, user_id=user_id) for user_id in user_ids)
    event.reminded_at = now
    if user_ids:
        _enqueue(session, BATCH_JOB, {"event_id": str(event.id)})
    session.flush()


# --- one batch -----------------------------------------------------------------------------------


def handle_event_batch(session: Session, payload: dict) -> None:
    event_id = _id(payload, "event_id")
    waiting = (
        select(EventDelivery.user_id)
        .where(EventDelivery.event_id == event_id, EventDelivery.status == "pending")
        .order_by(EventDelivery.user_id)
    )
    for user_id in session.scalars(waiting.limit(BATCH_SIZE)).all():
        event = session.get(Event, event_id, populate_existing=True)
        if not _sendable(event):
            _skip(session, event_id)  # cancelled or the window closed: nobody else is told
            return
        try:
            _serve(session, event, user_id)
        except Exception:
            # Skipped only if it failed before the mark; after it, they stay delivered.
            logger.exception("event reminder %s: serving one person failed", event_id)
            session.rollback()
            _skip(session, event_id, user_id)
    if session.scalar(waiting.limit(1)) is not None:
        _enqueue(session, BATCH_JOB, {"event_id": str(event_id)})


def _skip(session: Session, event_id: uuid.UUID, user_id: uuid.UUID | None = None) -> None:
    rows = update(EventDelivery).where(
        EventDelivery.event_id == event_id, EventDelivery.status == "pending"
    )
    if user_id is not None:
        rows = rows.where(EventDelivery.user_id == user_id)
    session.execute(rows.values(status="skipped"))
    session.commit()


def _serve(session: Session, event: Event, user_id: uuid.UUID) -> None:
    user = session.get(DbUser, user_id, populate_existing=True)
    if not _wants(session, event, user):
        _skip(session, event.id, user_id)
        return
    message = _message(session, event, user)
    mine = session.execute(
        update(EventDelivery)
        .where(
            EventDelivery.event_id == event.id,
            EventDelivery.user_id == user_id,
            EventDelivery.status == "pending",
        )
        .values(status="delivered", delivered_at=_now())
    ).rowcount
    session.commit()  # before the push: never twice
    if not mine:
        return
    failed = send_push(session, user_id=user_id, **message)
    if failed:
        _enqueue_retry(session, event, user_id, attempt=1, keys=failed)
    session.commit()


# --- devices worth another try -------------------------------------------------------------------


def _enqueue_retry(
    session: Session, event: Event, user_id: uuid.UUID, *, attempt: int, keys: list[str]
) -> None:
    """A few tries, further apart each time, none after the window."""
    if attempt > len(PUSH_RETRY_DELAYS_S):
        return
    when = _now() + timedelta(seconds=PUSH_RETRY_DELAYS_S[attempt - 1])
    if when < _closes(event):
        payload = {
            "event_id": str(event.id),
            "user_id": str(user_id),
            "attempt": attempt,
            "keys": keys,
        }
        _enqueue(session, RETRY_JOB, payload, when)


def handle_event_push_retry(session: Session, payload: dict) -> None:
    """Send again to the devices the push service turned away for now, and only those."""
    event_id, user_id = _id(payload, "event_id"), _id(payload, "user_id")
    attempt, keys = payload["attempt"], payload["keys"]
    event = session.get(Event, event_id, populate_existing=True)
    if not _sendable(event):
        return
    user = session.get(DbUser, user_id, populate_existing=True)
    if not _wants(session, event, user):
        return
    message = _message(session, event, user)
    mine = session.execute(
        update(EventDelivery)
        .where(
            EventDelivery.event_id == event_id,
            EventDelivery.user_id == user_id,
            EventDelivery.status == "delivered",
            EventDelivery.retries_used < attempt,
        )
        .values(retries_used=attempt)
    ).rowcount
    session.commit()  # before the push, as for the first send
    if not mine:
        return
    failed = send_push(session, user_id=user_id, only=set(keys), **message)
    if failed:
        _enqueue_retry(session, event, user_id, attempt=attempt + 1, keys=failed)

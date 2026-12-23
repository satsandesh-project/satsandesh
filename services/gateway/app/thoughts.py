"""Thought for the Day (contracts/chat/thoughts.py): the routes, the render job and the delivery.

**Made once per language.** Saving a draft enqueues one `thought_render` job, which asks the render
service for Telugu and Hindi (there is no English voice, so English is the source text, without
audio). It raises while anything is missing, so the queue retries with backoff. What it did get is
kept.

**Due times are ours.** Publishing writes one `thought_deliveries` row per person with a push
subscription, each with its own `due_at` (their hour, their time zone), and one job that becomes
claimable then. No clock or sweep of its own.

**At most once.** The delivery is marked and committed BEFORE the push. A crash between the two loses
that person's notification (the thought is still on their home card); it never sends two.

**Quiet hours** apply only to a window the person set themselves: the default 20:00-07:00 must not
silence an hour they chose.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from typing import Annotated
from zoneinfo import ZoneInfo

from contracts.ai.language import LanguageCode
from contracts.ai.render import RenderRequest
from contracts.chat.common import MediaRef
from contracts.chat.renderings import Rendering
from contracts.chat.thoughts import (
    ThoughtCreate,
    ThoughtList,
    ThoughtOut,
    ThoughtSaved,
    ThoughtSettings,
    TodayThought,
    TodayThoughtOut,
)
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.admin_org import require_admin
from app.ai_client import AiCallError, AiClient
from app.auth import get_current_user
from app.config import get_settings
from app.db.base import get_db
from app.db.models import (
    MediaObject,
    PushSubscription,
    Thought,
    ThoughtDelivery,
    ThoughtRendering,
)
from app.db.models import User as DbUser
from app.db.repository import enqueue_job
from app.jobs import PermanentJobError
from app.models import User
from app.pipeline import _rendering_audio
from app.push import is_quiet_hours, send_push

logger = logging.getLogger(__name__)

router = APIRouter(tags=["thoughts"])

RENDER_JOB = "thought_render"
DELIVERY_JOB = "thought_delivery"
PUSH_RETRY_JOB = "thought_push_retry"
PUSH_RETRY_DELAYS_S = (60, 300, 900)
# After a render fails, deliveries stop asking for this long and send the source text: otherwise
# a render outage costs one slow call per reader, all on the one job worker.
RENDER_COOLDOWN = timedelta(minutes=10)
_render_failed_at: dict[uuid.UUID, datetime] = {}
SOURCE_LANGUAGE = "en"
SPOKEN_LANGUAGES = ("te", "hi")
DEFAULT_ZONE = "Asia/Kolkata"
_PUSH_TITLES = {"te": "ఈ రోజు ఆలోచన", "hi": "आज का विचार", "en": "Thought for the day"}


def _now() -> datetime:
    return datetime.now(UTC)


def _ai_client() -> AiClient:
    return AiClient.from_settings(get_settings())


def _zone(user: DbUser) -> ZoneInfo:
    return ZoneInfo(user.timezone or DEFAULT_ZONE)


def _language_of(user: DbUser) -> str:
    return (user.preferred_language or SOURCE_LANGUAGE).split("-")[0].lower()


def due_at_for(day: date, user: DbUser) -> datetime:
    return datetime.combine(day, time(user.thought_delivery_hour), _zone(user)).astimezone(UTC)


def _today_for(user: DbUser, now: datetime) -> date:
    return now.astimezone(_zone(user)).date()


def _renderings_of(db: Session, thought_id: uuid.UUID) -> dict[str, ThoughtRendering]:
    rows = db.scalars(select(ThoughtRendering).where(ThoughtRendering.thought_id == thought_id))
    return {row.language: row for row in rows}


# --- rendering ---------------------------------------------------------------------------------


def _missing(db: Session, thought_id: uuid.UUID) -> list[str]:
    """Languages with no rendering yet, or with text but no voice."""
    rows = _renderings_of(db, thought_id)
    return [
        code
        for code in SPOKEN_LANGUAGES
        if code not in rows or rows[code].audio_media_object_id is None
    ]


def render_missing(db: Session, thought_id: uuid.UUID) -> list[str]:
    """Render what is missing and COMMIT it. Returns the languages still incomplete.

    The transaction is ended before the slow call (Postgres kills an idle one)."""
    thought = db.get(Thought, thought_id)
    wanted = _missing(db, thought_id) if thought is not None else []
    if not wanted:
        return []
    text, author = thought.text, SimpleNamespace(author_id=thought.created_by)
    db.commit()

    client = _ai_client()
    try:
        response = client.render(
            RenderRequest(pivot_text=text, target_languages=[LanguageCode(c) for c in wanted])
        )
    except AiCallError as exc:
        _render_failed_at[thought_id] = _now()
        logger.warning("thought %s: render unavailable: %s", thought_id, exc)
        return wanted
    finally:
        client.close()

    # Locked, so a draft replaced meanwhile is noticed and two workers do not write at once.
    if db.get(Thought, thought_id, with_for_update=True, populate_existing=True) is None:
        db.commit()
        return []
    for result in response.results:
        language, body = result.language.value, result.text.strip()
        if language not in wanted or not body:
            continue
        audio_id, reason = _rendering_audio(db, author, result)
        db.merge(
            ThoughtRendering(
                thought_id=thought_id,
                language=language,
                text=body,
                audio_media_object_id=audio_id,
                degraded_reason=reason,
            )
        )
    db.commit()
    return _missing(db, thought_id)


def _thought_id(payload: dict, key: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(payload[key]))
    except (KeyError, ValueError) as exc:
        raise PermanentJobError(f"the job needs a {key}: {payload!r}") from exc


def handle_thought_render(session: Session, payload: dict) -> None:
    thought_id = _thought_id(payload, "thought_id")
    if still := render_missing(session, thought_id):
        raise RuntimeError(f"thought {thought_id}: not fully rendered: {', '.join(still)}")


# --- delivery ----------------------------------------------------------------------------------


def _enqueue_delivery(db: Session, delivery: ThoughtDelivery) -> None:
    enqueue_job(
        db,
        job_type=DELIVERY_JOB,
        payload={"delivery_id": str(delivery.id)},
        next_attempt_at=delivery.due_at,
    )


def _schedule(db: Session, thought: Thought, user: DbUser, now: datetime) -> None:
    """One person's delivery of one thought, unless it exists or their day has passed."""
    if thought.date < _today_for(user, now):
        return
    exists = db.scalar(
        select(ThoughtDelivery.id).where(
            ThoughtDelivery.user_id == user.id, ThoughtDelivery.thought_id == thought.id
        )
    )
    if exists is not None:
        return
    delivery = ThoughtDelivery(
        user_id=user.id, thought_id=thought.id, due_at=max(due_at_for(thought.date, user), now)
    )
    db.add(delivery)
    db.flush()
    _enqueue_delivery(db, delivery)


def schedule_for_user(db: Session, user_id: uuid.UUID) -> None:
    """For someone who has just subscribed to push: today's and later published thoughts."""
    user = db.get(DbUser, user_id)
    if user is None:
        return
    now = _now()
    published = select(Thought).where(
        Thought.status == "published", Thought.date >= _today_for(user, now)
    )
    for thought in db.scalars(published):
        _schedule(db, thought, user, now)


def handle_thought_delivery(session: Session, payload: dict) -> None:
    delivery_id = _thought_id(payload, "delivery_id")
    delivery = session.get(ThoughtDelivery, delivery_id)
    if delivery is None or delivery.status != "pending":
        return
    thought_id = delivery.thought_id
    user = session.get(DbUser, delivery.user_id)
    language = _language_of(user)
    failed_at = _render_failed_at.get(thought_id)
    cooling = failed_at is not None and _now() - failed_at < RENDER_COOLDOWN
    missing = language in SPOKEN_LANGUAGES and language not in _renderings_of(session, thought_id)
    if missing and not cooling:
        render_missing(session, thought_id)  # one more try; the source text goes out if it fails

    delivery = session.get(
        ThoughtDelivery, delivery_id, with_for_update=True, populate_existing=True
    )
    if delivery is None or delivery.status != "pending":
        return
    user = session.get(DbUser, delivery.user_id, populate_existing=True)
    thought = session.get(Thought, thought_id)
    now = _now()
    if thought.date < _today_for(user, now):
        delivery.status = "skipped"  # yesterday's thought is not today's
        return
    due = due_at_for(thought.date, user)
    if now < due:  # their hour or time zone moved later since this job was made
        if delivery.due_at != due:
            delivery.due_at = due
            _enqueue_delivery(session, delivery)
        return
    chose_window = user.quiet_hours_start is not None or user.quiet_hours_end is not None
    if chose_window and is_quiet_hours(
        timezone=user.timezone,
        quiet_hours_start=user.quiet_hours_start,
        quiet_hours_end=user.quiet_hours_end,
        now=now,
    ):
        delivery.status = "skipped"
        return

    own = _renderings_of(session, thought_id).get(_language_of(user))
    title = _PUSH_TITLES.get(_language_of(user), _PUSH_TITLES[SOURCE_LANGUAGE])
    body = own.text if own is not None else thought.text
    user_id = user.id
    delivery.status = "delivered"
    delivery.delivered_at = now
    session.commit()  # before the push: never twice
    failed = send_push(session, user_id=user_id, title=title, body=body)
    if failed:
        _enqueue_push_retry(session, delivery_id, attempt=1, keys=failed)


def _enqueue_push_retry(db: Session, delivery_id: uuid.UUID, *, attempt: int, keys: list) -> None:
    enqueue_job(
        db,
        job_type=PUSH_RETRY_JOB,
        payload={"delivery_id": str(delivery_id), "attempt": attempt, "keys": keys},
        next_attempt_at=_now() + timedelta(seconds=PUSH_RETRY_DELAYS_S[attempt - 1]),
    )


def handle_thought_push_retry(session: Session, payload: dict) -> None:
    """Send again to the devices the push service refused for now. Stops after the last delay,
    and once the day has passed for that person."""
    delivery = session.get(ThoughtDelivery, _thought_id(payload, "delivery_id"))
    if delivery is None or delivery.status != "delivered":
        return
    user = session.get(DbUser, delivery.user_id)
    thought = session.get(Thought, delivery.thought_id)
    if thought.date < _today_for(user, _now()):
        return
    language = _language_of(user)
    own = _renderings_of(session, thought.id).get(language)
    failed = send_push(
        session,
        user_id=user.id,
        title=_PUSH_TITLES.get(language, _PUSH_TITLES[SOURCE_LANGUAGE]),
        body=own.text if own is not None else thought.text,
        only=set(payload["keys"]),
    )
    attempt = payload["attempt"] + 1
    if failed and attempt <= len(PUSH_RETRY_DELAYS_S):
        _enqueue_push_retry(session, delivery.id, attempt=attempt, keys=failed)


# --- what a reader sees ------------------------------------------------------------------------


def _rendering_out(db: Session, row: ThoughtRendering, *, audio: bool = True) -> Rendering:
    media = None
    if audio and row.audio_media_object_id is not None:
        media = db.get(MediaObject, row.audio_media_object_id)
    return Rendering(
        language=row.language,
        text=row.text,
        audio=None
        if media is None
        else MediaRef(uri=f"media:{media.id}", format=media.format, duration_ms=media.duration_ms),
        degraded_reason=row.degraded_reason,
    )


def _out(db: Session, thought: Thought) -> ThoughtOut:
    rows = _renderings_of(db, thought.id)
    return ThoughtOut(
        id=str(thought.id),
        date=thought.date,
        text=thought.text,
        source_language=thought.source_language,
        status=thought.status,
        renderings=[_rendering_out(db, rows[code]) for code in sorted(rows)],
        created_by=str(thought.created_by),
        created_at=thought.created_at,
        published_at=thought.published_at,
    )


def _thought_or_404(db: Session, thought_id: str, *, lock: bool = False) -> Thought:
    try:
        key = uuid.UUID(thought_id)
    except ValueError:
        key = None
    thought = db.get(Thought, key, with_for_update=lock) if key else None
    if thought is None:
        raise HTTPException(status_code=404, detail="Thought not found")
    return thought


# --- routes ------------------------------------------------------------------------------------

_PUBLISHED = HTTPException(status_code=409, detail="That date's thought is already published")


@router.post("/admin/thoughts", response_model=ThoughtSaved, status_code=201)
def save_thought(
    body: ThoughtCreate,
    admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ThoughtSaved:
    existing = db.scalar(select(Thought).where(Thought.date == body.date).with_for_update())
    if existing is not None:
        if existing.status == "published":
            raise _PUBLISHED
        # A new row, so a render still running for the old text cannot land on the new one.
        db.execute(delete(Thought).where(Thought.id == existing.id))
    thought = Thought(
        date=body.date,
        text=body.text,
        source_language=body.source_language,
        created_by=admin.id,
    )
    try:
        db.add(thought)
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="That date was just saved by someone else")
    db.add(
        ThoughtRendering(
            thought_id=thought.id,
            language=SOURCE_LANGUAGE,
            text=body.text,
            degraded_reason="text_only",
        )
    )
    enqueue_job(db, job_type=RENDER_JOB, payload={"thought_id": str(thought.id)})
    db.commit()
    return ThoughtSaved(thought=_out(db, thought))


@router.get("/admin/thoughts", response_model=ThoughtList)
def list_thoughts(
    start: Annotated[date, Query(alias="from")],
    end: Annotated[date, Query(alias="to")],
    _admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ThoughtList:
    if end - start > timedelta(days=92):
        raise HTTPException(status_code=422, detail="Ask for at most three months at a time")
    query = select(Thought).where(Thought.date.between(start, end)).order_by(Thought.date)
    return ThoughtList(items=[_out(db, t) for t in db.scalars(query)])


@router.get("/admin/thoughts/{thought_id}", response_model=ThoughtSaved)
def read_thought(
    thought_id: str, _admin: DbUser = Depends(require_admin), db: Session = Depends(get_db)
) -> ThoughtSaved:
    return ThoughtSaved(thought=_out(db, _thought_or_404(db, thought_id)))


@router.post("/admin/thoughts/{thought_id}/publish", response_model=ThoughtSaved)
def publish_thought(
    thought_id: str, _admin: DbUser = Depends(require_admin), db: Session = Depends(get_db)
) -> ThoughtSaved:
    thought = _thought_or_404(db, thought_id, lock=True)
    if thought.status == "draft":  # publishing twice changes nothing
        now = _now()
        thought.status = "published"
        thought.published_at = now
        subscribed = select(DbUser).where(DbUser.id.in_(select(PushSubscription.user_id)))
        for user in db.scalars(subscribed):
            _schedule(db, thought, user, now)
        db.commit()
    return ThoughtSaved(thought=_out(db, thought))


def _row_for(user: User, db: Session) -> DbUser:
    try:
        row = db.get(DbUser, uuid.UUID(user.id))
    except ValueError:
        row = None
    if row is None:
        raise HTTPException(status_code=404, detail="No settings for this identity")
    return row


@router.get("/thoughts/today", response_model=TodayThoughtOut)
def today(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> TodayThoughtOut:
    reader = _row_for(user, db)
    thought = db.scalar(
        select(Thought).where(
            Thought.date == _today_for(reader, _now()), Thought.status == "published"
        )
    )
    if thought is None:
        return TodayThoughtOut()
    rows = _renderings_of(db, thought.id)
    own = rows.get(_language_of(reader))
    return TodayThoughtOut(
        thought=TodayThought(
            id=str(thought.id),
            date=thought.date,
            rendering=_rendering_out(
                db, own or rows[SOURCE_LANGUAGE], audio=reader.tts_on is not False
            ),
            translated=own is not None,
        )
    )


@router.get("/me/thought-settings", response_model=ThoughtSettings)
def get_thought_settings(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ThoughtSettings:
    return ThoughtSettings(delivery_hour=_row_for(user, db).thought_delivery_hour)


@router.put("/me/thought-settings", response_model=ThoughtSettings)
def put_thought_settings(
    body: ThoughtSettings,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ThoughtSettings:
    row = _row_for(user, db)
    row.thought_delivery_hour = body.delivery_hour
    now = _now()
    pending = select(ThoughtDelivery).where(
        ThoughtDelivery.user_id == row.id, ThoughtDelivery.status == "pending"
    )
    for delivery in db.scalars(pending.with_for_update()):
        thought = db.get(Thought, delivery.thought_id)
        due = max(due_at_for(thought.date, row), now)
        if due != delivery.due_at:
            delivery.due_at = due
            _enqueue_delivery(db, delivery)
    db.commit()
    return ThoughtSettings(delivery_hour=body.delivery_hour)

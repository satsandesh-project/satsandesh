"""The festival and event calendar's tables and the rules that change them (contracts/chat/events.py;
OPEN_QUESTIONS 62-70). No routes and no sending here.

Nothing here commits: the caller's transaction is the unit.

**Text versions.** `events.text_version` counts the reminder sentence. A new sentence bumps it and
empties the Telugu and Hindi renderings, so old audio can never be heard against new words, and the
`event_render` job (app/events_render.py) throws away a result made for an earlier version. Titles
are typed by the admin and never rendered, so they do not bump it.

**States.** A change to a published event returns it to `draft` (publish it again). Once
`reminded_at` is set nothing but cancelling is possible. An event that was ever published
(`published_at` set) is cancelled, not deleted, so it cannot silently vanish.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, date, datetime, time

import sqlalchemy as sa
from contracts.chat.events import IST, default_reminder_due_at, event_over_at
from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.base import Base
from app.db.models import Membership
from app.id import generate_uuid7

LANGUAGES = ("en", "te", "hi")
SPOKEN_LANGUAGES = ("te", "hi")  # English is the source text, with no audio
_CHANGEABLE = ("date", "start_time", "place", "circle_id", "reminder_text", "reminder_due_at")


def _uuid_column(*args, **kwargs) -> Mapped[uuid.UUID]:
    return mapped_column(PGUUID(as_uuid=True), *args, **kwargs)


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'cancelled')", name="ck_events_status"
        ),
        sa.Index("ix_events_date", "date", "start_time"),
    )

    id: Mapped[uuid.UUID] = _uuid_column(primary_key=True, default=generate_uuid7)
    date: Mapped[date] = mapped_column(sa.Date, nullable=False)
    start_time: Mapped[time | None] = mapped_column(sa.Time)
    place: Mapped[str | None] = mapped_column(sa.Text)
    # NULL means everyone. CASCADE: a circle's event means nothing without the circle.
    circle_id: Mapped[uuid.UUID | None] = _uuid_column(
        sa.ForeignKey("circles.id", ondelete="CASCADE")
    )
    reminder_text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    text_version: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("1")
    )
    reminder_due_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default=sa.text("'draft'"))
    # RESTRICT: an admin's events are the organisation's record.
    created_by: Mapped[uuid.UUID] = _uuid_column(
        sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    published_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    reminded_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class EventText(Base):
    """One language of one event: the typed title, and the reminder's words and voice."""

    __tablename__ = "event_texts"
    __table_args__ = (
        sa.CheckConstraint("language IN ('en', 'te', 'hi')", name="ck_event_texts_language"),
    )

    event_id: Mapped[uuid.UUID] = _uuid_column(
        sa.ForeignKey("events.id", ondelete="CASCADE"), primary_key=True
    )
    language: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    title: Mapped[str | None] = mapped_column(sa.Text)
    text: Mapped[str | None] = mapped_column(sa.Text)
    audio_media_object_id: Mapped[uuid.UUID | None] = _uuid_column(
        sa.ForeignKey("media_objects.id", ondelete="SET NULL")
    )
    degraded_reason: Mapped[str | None] = mapped_column(sa.Text)


class EventDelivery(Base):
    """One person's reminder for one event: at most one, ever."""

    __tablename__ = "event_deliveries"
    __table_args__ = (
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'skipped')", name="ck_event_deliveries_status"
        ),
        sa.UniqueConstraint("event_id", "user_id", name="uq_event_deliveries_event_user"),
    )

    id: Mapped[uuid.UUID] = _uuid_column(primary_key=True, default=generate_uuid7)
    event_id: Mapped[uuid.UUID] = _uuid_column(
        sa.ForeignKey("events.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = _uuid_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        sa.Text, nullable=False, server_default=sa.text("'pending'")
    )
    delivered_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    # Push retries already begun: saved before each one, so a retry job run again sends nothing.
    retries_used: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("0")
    )


class EventRefused(Exception):
    """A rule of the calendar refused the change; nothing was written."""


class NotChangeable(EventRefused):
    """This event's state does not allow that (a route answers 409)."""


class ReminderAfterEvent(EventRefused):
    """The reminder would come after the event's day is over (a route answers 422)."""


class AudioMissing(EventRefused):
    """Telugu or Hindi audio is missing and the admin did not accept that."""

    def __init__(self, languages: list[str]) -> None:
        super().__init__(f"no audio yet for: {', '.join(languages)}")
        self.languages = languages


def reader_language(preferred_language: str | None) -> str:
    """en, te or hi: the primary subtag of the person's language, English for any other."""
    code = (preferred_language or "en").split("-")[0].lower()
    return code if code in LANGUAGES else "en"


def words_for(texts: dict[str, EventText], language: str) -> EventText:
    """The reminder in `language` if its words were made, else the English sentence."""
    own = texts.get(language)
    return own if own is not None and own.text else texts["en"]


def today_in_india(now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(IST).date()


def _check_due(due: datetime, day: date) -> None:
    if due >= event_over_at(day):
        raise ReminderAfterEvent("the reminder would be after the event is over")


def get_event(session: Session, event_id: uuid.UUID, *, lock: bool = False) -> Event | None:
    """The event as it is now; `lock` holds its row until the transaction ends."""
    return session.get(Event, event_id, with_for_update=lock, populate_existing=True)


def texts(session: Session, event_id: uuid.UUID) -> dict[str, EventText]:
    rows = session.scalars(select(EventText).where(EventText.event_id == event_id))
    return {row.language: row for row in rows}


def missing_audio(session: Session, event_id: uuid.UUID) -> list[str]:
    """The spoken languages with no voice yet."""
    rows = texts(session, event_id)
    return [
        code
        for code in SPOKEN_LANGUAGES
        if code not in rows or rows[code].audio_media_object_id is None
    ]


def create_event(
    session: Session,
    *,
    created_by: uuid.UUID,
    date: date,
    start_time: time | None,
    titles: Mapping[str, str | None],
    place: str | None,
    circle_id: uuid.UUID | None,
    reminder_text: str,
    reminder_due_at: datetime | None = None,
    now: datetime | None = None,
) -> Event:
    """A new draft, with its three language rows. The caller commits, then enqueues the render."""
    due = reminder_due_at or default_reminder_due_at(date)
    _check_due(due, date)
    event = Event(
        date=date,
        start_time=start_time,
        place=place,
        circle_id=circle_id,
        reminder_text=reminder_text,
        text_version=1,
        reminder_due_at=due,
        status="draft",
        created_by=created_by,
        created_at=now or datetime.now(UTC),
    )
    session.add(event)
    session.flush()
    session.add(
        EventText(
            event_id=event.id,
            language="en",
            title=titles.get("en"),
            text=reminder_text,
            degraded_reason="text_only",
        )
    )
    for code in SPOKEN_LANGUAGES:
        session.add(EventText(event_id=event.id, language=code, title=titles.get(code)))
    session.flush()
    return event


def update_event(
    session: Session, event: Event, changes: Mapping[str, object], *, now: datetime | None = None
) -> bool:
    """Apply a patch: only the keys given change (`titles` holds only the languages sent, and a
    `reminder_due_at` of None means the default). Returns True if the sentence changed, so the
    caller must enqueue a render. Lock the event first (`get_event(lock=True)`)."""
    if event.status == "cancelled" or event.reminded_at is not None:
        raise NotChangeable("this event can only be cancelled, not changed")
    new = {name: changes.get(name, getattr(event, name)) for name in _CHANGEABLE}
    if "reminder_due_at" in changes:
        new["reminder_due_at"] = changes["reminder_due_at"] or default_reminder_due_at(new["date"])
    elif event.reminder_due_at == default_reminder_due_at(event.date):
        new["reminder_due_at"] = default_reminder_due_at(new["date"])  # a default follows the date
    _check_due(new["reminder_due_at"], new["date"])

    rows = texts(session, event.id)
    titles = {
        code: title
        for code, title in dict(changes.get("titles") or {}).items()
        if rows[code].title != title
    }
    changed = [name for name in _CHANGEABLE if new[name] != getattr(event, name)]
    if not changed and not titles:
        return False  # nothing changed: a published event stays published

    new_sentence = "reminder_text" in changed
    for name in changed:
        setattr(event, name, new[name])
    for code, title in titles.items():
        rows[code].title = title
    if new_sentence:
        event.text_version += 1
        rows["en"].text = event.reminder_text
        for code in SPOKEN_LANGUAGES:
            rows[code].text = None
            rows[code].audio_media_object_id = None
            rows[code].degraded_reason = None
    event.status = "draft"  # "tomorrow" may no longer be true
    session.flush()
    return new_sentence


def publish(
    session: Session, event: Event, *, accept_missing_audio: bool, now: datetime | None = None
) -> None:
    if event.status == "cancelled":
        raise NotChangeable("a cancelled event cannot be published")
    if event.status == "published":
        return
    missing = missing_audio(session, event.id)
    if missing and not accept_missing_audio:
        raise AudioMissing(missing)
    event.status = "published"
    event.published_at = now or datetime.now(UTC)
    session.flush()


def cancel(session: Session, event: Event) -> None:
    if event.published_at is None:
        raise NotChangeable("it was never published: delete it instead")
    event.status = "cancelled"
    session.flush()


def delete_draft(session: Session, event: Event) -> None:
    if event.status != "draft" or event.published_at is not None or event.reminded_at is not None:
        raise NotChangeable("people have seen this event: cancel it")
    session.execute(delete(Event).where(Event.id == event.id))


# All-day events first, then by time; the id (a UUIDv7) keeps equal ones in the order made.
_ORDER = (Event.date, Event.start_time.asc().nulls_first(), Event.id)


def list_events(session: Session, start: date, end: date) -> list[Event]:
    """Every event in the range, any state (the admin's list)."""
    return list(
        session.scalars(select(Event).where(Event.date.between(start, end)).order_by(*_ORDER))
    )


def visible_events(session: Session, user_id: uuid.UUID, start: date, end: date) -> list[Event]:
    """What this reader may see: published or cancelled, for everyone or for a circle of theirs."""
    mine = select(Membership.circle_id).where(Membership.user_id == user_id)
    return list(
        session.scalars(
            select(Event)
            .where(
                Event.date.between(start, end),
                Event.status != "draft",
                or_(Event.circle_id.is_(None), Event.circle_id.in_(mine)),
            )
            .order_by(*_ORDER)
        )
    )

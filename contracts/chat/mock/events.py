"""The calendar in the mock chat gateway: the rules and status codes of contracts/chat/events.py.

**Its audio is a placeholder** (a few bytes of silent WAV header), and its "translation" is the
English sentence with the language in front. It never sends anything: a published event's reminder
counts as `sent` once its time passes, and as `missed` if it was published after its sending window
had closed. Admins
are `X-Mock-Role: admin`; a reader is `X-Mock-User-Id`, reading `X-Mock-Language` (default `te`).
Put a language in `FAILING_LANGUAGES` to see an event whose audio could not be made. In memory.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response

from contracts.chat.events import (
    MAX_LIST_DAYS,
    EventAdminList,
    EventAdminOut,
    EventCreate,
    EventLanguageOut,
    EventList,
    EventOut,
    EventPublish,
    EventReminderOut,
    EventStatus,
    EventTitles,
    EventUpdate,
    ReminderState,
    default_reminder_due_at,
    event_over_at,
    reminder_window_closes_at,
)
from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.renderings import RenderingDegradedReason

router = APIRouter(tags=["events"])

FAILING_LANGUAGES: set[str] = set()
_PLACEHOLDER_WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 28


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class _Event:
    id: str
    date: date
    start_time: object
    titles: EventTitles
    place: str | None
    circle_id: str | None
    reminder_text: str
    reminder_due_at: datetime
    created_by: str
    created_at: datetime
    status: EventStatus = EventStatus.DRAFT
    published_at: datetime | None = None
    failed: frozenset = frozenset()


_events: dict[str, _Event] = {}


def reset() -> None:
    _events.clear()
    FAILING_LANGUAGES.clear()


def _closes(event: _Event) -> datetime:
    return reminder_window_closes_at(event.reminder_due_at, event.date)


def _reminder_state(event: _Event) -> ReminderState:
    if _was_sent(event):
        return ReminderState.SENT
    if event.status is not EventStatus.PUBLISHED:
        return ReminderState.NOT_SCHEDULED
    return ReminderState.MISSED if _now() >= _closes(event) else ReminderState.SCHEDULED


def _was_sent(event: _Event) -> bool:
    """The mock sends nothing: "sent" means it was published inside the window and its time has
    passed."""
    published = event.published_at
    return published is not None and published < _closes(event) and event.reminder_due_at <= _now()


def _will_be_sent(event: _Event) -> bool:
    return (
        event.status is not EventStatus.CANCELLED
        and not _was_sent(event)
        and _now() < _closes(event)
    )


def _languages(event: _Event) -> list[EventLanguageOut]:
    english = EventLanguageOut(
        language="en",
        title=event.titles.en,
        text=event.reminder_text,
        has_audio=False,
        degraded_reason=RenderingDegradedReason.TEXT_ONLY,
    )
    rows = [english]
    for language in ("te", "hi"):
        failed = language in event.failed
        rows.append(
            EventLanguageOut(
                language=language,
                title=getattr(event.titles, language),
                text=f"[{language}] {event.reminder_text}",
                has_audio=not failed,
                degraded_reason=RenderingDegradedReason.TTS_SKIPPED if failed else None,
            )
        )
    return rows


def _admin_out(event: _Event) -> EventAdminOut:
    state = _reminder_state(event)
    return EventAdminOut(
        id=event.id,
        date=event.date,
        start_time=event.start_time,
        titles=event.titles,
        place=event.place,
        circle_id=event.circle_id,
        reminder_text=event.reminder_text,
        reminder_due_at=event.reminder_due_at,
        status=event.status,
        reminder_state=state,
        reminder_will_be_sent=_will_be_sent(event),
        languages=_languages(event),
        created_by=event.created_by,
        created_at=event.created_at,
        published_at=event.published_at,
        reminded_at=event.reminder_due_at if state is ReminderState.SENT else None,
    )


def _find(event_id: str) -> _Event:
    event = _events.get(event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return event


def _check_circle(circle_id: str | None) -> None:
    from contracts.chat.mock import app as mock_app

    if circle_id is not None and circle_id not in mock_app._circles:
        raise HTTPException(status_code=404, detail="Circle not found")


def _check_due(due: datetime, day: date) -> None:
    if due >= event_over_at(day):
        raise HTTPException(status_code=422, detail="The reminder would be after the event is over")


# --- admin ---------------------------------------------------------------------------------------


@router.post("/events", response_model=EventAdminOut, status_code=201)
def create_event(
    body: EventCreate, admin_id: str = Depends(mock_admin._require_admin)
) -> EventAdminOut:
    _check_circle(body.circle_id)
    due = body.reminder_due_at or default_reminder_due_at(body.date)
    _check_due(due, body.date)
    event = _Event(
        id=str(uuid.uuid4()),
        date=body.date,
        start_time=body.start_time,
        titles=body.titles,
        place=body.place,
        circle_id=body.circle_id,
        reminder_text=body.reminder_text,
        reminder_due_at=due,
        created_by=admin_id,
        created_at=_now(),
        failed=frozenset(FAILING_LANGUAGES),
    )
    _events[event.id] = event
    return _admin_out(event)


@router.get("/events/manage", response_model=EventAdminList)
def manage_events(
    start: date = Query(alias="from"),
    end: date = Query(alias="to"),
    _admin: str = Depends(mock_admin._require_admin),
) -> EventAdminList:
    if end < start:
        raise HTTPException(status_code=422, detail="`to` is before `from`")
    chosen = sorted((e for e in _events.values() if start <= e.date <= end), key=_order)
    return EventAdminList(items=[_admin_out(e) for e in chosen])


def _order(event: _Event):
    return (event.date, event.start_time is not None, str(event.start_time), event.created_at)


@router.patch("/events/{event_id}", response_model=EventAdminOut)
def change_event(
    event_id: str, body: EventUpdate, _admin: str = Depends(mock_admin._require_admin)
) -> EventAdminOut:
    event = _find(event_id)
    if event.status is EventStatus.CANCELLED or _was_sent(event):
        raise HTTPException(status_code=409, detail="This event can only be cancelled, not changed")
    sent = body.model_fields_set
    new = {name: getattr(event, name) for name in _CHANGEABLE}
    for name in ("date", "start_time", "place", "circle_id", "reminder_text"):
        if name in sent:
            new[name] = getattr(body, name)
    if "titles" in sent:
        changed = body.titles.model_dump(include=body.titles.model_fields_set)
        new["titles"] = event.titles.model_copy(update=changed)
    if "reminder_due_at" in sent:
        new["reminder_due_at"] = body.reminder_due_at or default_reminder_due_at(new["date"])
    elif event.reminder_due_at == default_reminder_due_at(event.date):
        new["reminder_due_at"] = default_reminder_due_at(new["date"])  # a default follows the date
    _check_circle(new["circle_id"])
    _check_due(new["reminder_due_at"], new["date"])
    if all(new[name] == getattr(event, name) for name in _CHANGEABLE):
        return _admin_out(event)  # nothing changed: a published event stays published
    if new["reminder_text"] != event.reminder_text:
        event.failed = frozenset(FAILING_LANGUAGES)  # it is rendered again
    for name in _CHANGEABLE:
        setattr(event, name, new[name])
    event.status = EventStatus.DRAFT  # "tomorrow" may no longer be true: publish it again
    return _admin_out(event)


_CHANGEABLE = (
    "date",
    "start_time",
    "titles",
    "place",
    "circle_id",
    "reminder_text",
    "reminder_due_at",
)


@router.post("/events/{event_id}/publish", response_model=EventAdminOut)
def publish_event(
    event_id: str, body: EventPublish, _admin: str = Depends(mock_admin._require_admin)
) -> EventAdminOut:
    event = _find(event_id)
    if event.status is EventStatus.CANCELLED:
        raise HTTPException(status_code=409, detail="A cancelled event cannot be published")
    if event.status is EventStatus.PUBLISHED:
        return _admin_out(event)
    missing = [
        row.language for row in _languages(event) if row.language != "en" and not row.has_audio
    ]
    if missing and not body.accept_missing_audio:
        raise HTTPException(status_code=409, detail=f"No audio yet for: {', '.join(missing)}")
    event.status = EventStatus.PUBLISHED
    event.published_at = _now()
    return _admin_out(event)


@router.post("/events/{event_id}/cancel", response_model=EventAdminOut)
def cancel_event(event_id: str, _admin: str = Depends(mock_admin._require_admin)) -> EventAdminOut:
    event = _find(event_id)
    if event.published_at is None:
        raise HTTPException(status_code=409, detail="It was never published: delete it instead")
    event.status = EventStatus.CANCELLED
    return _admin_out(event)


@router.delete("/events/{event_id}", status_code=204)
def delete_event(event_id: str, _admin: str = Depends(mock_admin._require_admin)) -> Response:
    event = _find(event_id)
    if event.status is not EventStatus.DRAFT or event.published_at is not None:
        raise HTTPException(status_code=409, detail="People have seen this event: cancel it")
    del _events[event_id]
    return Response(status_code=204)


@router.get("/events/{event_id}/renderings/{language}/audio")
def preview_audio(
    event_id: str, language: str, _admin: str = Depends(mock_admin._require_admin)
) -> Response:
    event = _find(event_id)
    if not any(r.language == language and r.has_audio for r in _languages(event)):
        raise HTTPException(status_code=404, detail="No audio for this language")
    return Response(content=_PLACEHOLDER_WAV, media_type="audio/wav")


# --- what a reader sees --------------------------------------------------------------------------


def _visible(event: _Event, user_id: str) -> bool:
    from contracts.chat.mock import app as mock_app

    if event.status is EventStatus.DRAFT:
        return False
    if event.circle_id is None:
        return True
    return any(m.user_id == user_id for m in mock_app._memberships.get(event.circle_id, []))


def _reminder(event: _Event, language: str) -> EventReminderOut | None:
    due = event.status is EventStatus.PUBLISHED and event.reminder_due_at <= _now()
    if not due or _now() >= event_over_at(event.date):
        return None
    rows = {r.language: r for r in _languages(event)}
    row = rows.get(language, rows["en"])
    return EventReminderOut(
        text=row.text,
        language=row.language,
        translated=row.language != "en",
        has_audio=row.has_audio,
    )


def _reader_out(event: _Event, language: str) -> EventOut:
    return EventOut(
        id=event.id,
        date=event.date,
        start_time=event.start_time,
        title=getattr(event.titles, language, None) or event.titles.en,
        place=event.place,
        status=event.status,
        reminder=_reminder(event, language),
    )


def _seen(event_id: str, user_id: str) -> _Event:
    event = _events.get(event_id)
    if event is None or not _visible(event, user_id):
        raise HTTPException(status_code=404, detail="Event not found")
    return event


@router.get("/events", response_model=EventList)
def list_events(
    start: date = Query(alias="from"),
    end: date = Query(alias="to"),
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_language: str = Header(default="te"),
) -> EventList:
    if end < start or end - start >= timedelta(days=MAX_LIST_DAYS):
        raise HTTPException(status_code=422, detail=f"Ask for 1 to {MAX_LIST_DAYS} days")
    chosen = sorted(
        (e for e in _events.values() if start <= e.date <= end and _visible(e, x_mock_user_id)),
        key=_order,
    )
    return EventList(items=[_reader_out(e, x_mock_language) for e in chosen])


@router.get("/events/{event_id}", response_model=EventOut)
def read_event(
    event_id: str,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_language: str = Header(default="te"),
) -> EventOut:
    return _reader_out(_seen(event_id, x_mock_user_id), x_mock_language)


@router.get("/events/{event_id}/audio")
def read_audio(
    event_id: str,
    x_mock_user_id: str = Header(default="mock-user-1"),
    x_mock_language: str = Header(default="te"),
) -> Response:
    reminder = _reminder(_seen(event_id, x_mock_user_id), x_mock_language)
    if reminder is None or not reminder.has_audio:
        raise HTTPException(status_code=404, detail="No reminder to play")
    return Response(content=_PLACEHOLDER_WAV, media_type="audio/wav")

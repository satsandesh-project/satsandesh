"""The festival and event calendar's routes. The rules and status codes are
contracts/chat/events.py's (the mock enforces the same); the tables' rules are app/db/events.py's.

Admins write with a signed token (`require_admin`); anyone signed in reads what they may see. A
draft, another circle's event and an unknown id are one and the same 404.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from datetime import date as Date
from typing import Annotated

from contracts.chat.events import (
    IST,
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
    event_over_at,
    reminder_window_closes_at,
)
from contracts.chat.renderings import RenderingDegradedReason
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import events_reminder, events_render
from app.admin_org import require_admin
from app.auth import get_current_user
from app.db import events as store
from app.db.base import Base, get_db
from app.db.events import Event, EventText
from app.db.models import Circle, MediaObject, Membership
from app.db.models import User as DbUser
from app.media_storage import get_media_storage
from app.models import User

router = APIRouter(tags=["events"])

From = Annotated[Date, Query(alias="from")]
To = Annotated[Date, Query(alias="to")]

_NOT_FOUND = HTTPException(status_code=404, detail="Event not found")
_AUDIO_TYPES = {"wav_pcm16": "audio/wav", "ogg_opus": "audio/ogg", "mp3": "audio/mpeg"}


def _now() -> datetime:
    return datetime.now(UTC)


def _uuid(value: str, error: HTTPException = _NOT_FOUND) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise error from None


def _event(db: Session, event_id: str, *, lock: bool = False) -> Event:
    event = store.get_event(db, _uuid(event_id), lock=lock)
    if event is None:
        raise _NOT_FOUND
    return event


def _circle(db: Session, circle_id: str | None) -> uuid.UUID | None:
    if circle_id is None:
        return None
    missing = HTTPException(status_code=404, detail="Circle not found")
    found = db.get(Circle, _uuid(circle_id, missing))
    if found is None:
        raise missing
    return found.id


def _refused(error: store.EventRefused) -> HTTPException:
    status = 422 if isinstance(error, store.ReminderAfterEvent) else 409
    return HTTPException(status_code=status, detail=str(error))


def _texts(db: Session, rows: list[Event]) -> dict[uuid.UUID, dict[str, EventText]]:
    """Every language of every event given, in one query."""
    found: dict[uuid.UUID, dict[str, EventText]] = {row.id: {} for row in rows}
    if rows:
        for text in db.scalars(select(EventText).where(EventText.event_id.in_(found))):
            found[text.event_id][text.language] = text
    return found


# --- audio files ---------------------------------------------------------------------------------


def _audio_ids(texts: dict[str, EventText]) -> set[uuid.UUID]:
    return {row.audio_media_object_id for row in texts.values() if row.audio_media_object_id}


def _delete_unused(db: Session, ids: set[uuid.UUID]) -> set[uuid.UUID]:
    """Delete the rows of the media nothing points at any more, and say which: the same words by
    the same admin are stored once, so another event or a thought may hold the same file."""
    unused = set(ids)
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            if unused and any(
                fk.column.table.name == "media_objects" for fk in column.foreign_keys
            ):
                unused -= set(db.scalars(select(column).where(column.in_(unused))))
    if unused:
        db.execute(delete(MediaObject).where(MediaObject.id.in_(unused)))
    return unused


def _remove_files(ids: set[uuid.UUID]) -> None:
    """After the commit: a failure here leaves a file with no row, never a row with no file."""
    for media_id in ids:
        get_media_storage().delete(str(media_id))


# --- what the admin sees -------------------------------------------------------------------------


def _closes(event: Event) -> datetime:
    return reminder_window_closes_at(event.reminder_due_at, event.date)


def _reminder_state(event: Event) -> ReminderState:
    if event.reminded_at is not None:
        return ReminderState.SENT
    if event.status != "published":
        return ReminderState.NOT_SCHEDULED
    return ReminderState.MISSED if _now() >= _closes(event) else ReminderState.SCHEDULED


def _given_up(db: Session, event: Event, texts: dict[str, EventText]) -> set[str]:
    """The voices nobody is making any more: no audio, no reason, and no render job left (the speech
    service was down for every attempt). They have to be reported, or the admin page would wait."""
    silent = {
        code
        for code in store.SPOKEN_LANGUAGES
        if texts[code].audio_media_object_id is None and texts[code].degraded_reason is None
    }
    return silent if silent and not events_render.render_pending(db, event) else set()


def _admin_out(db: Session, event: Event, texts: dict[str, EventText]) -> EventAdminOut:
    given_up = _given_up(db, event, texts)
    return EventAdminOut(
        id=str(event.id),
        date=event.date,
        start_time=event.start_time,
        titles=EventTitles(**{code: texts[code].title for code in store.LANGUAGES}),
        place=event.place,
        circle_id=None if event.circle_id is None else str(event.circle_id),
        reminder_text=event.reminder_text,
        reminder_due_at=event.reminder_due_at.astimezone(IST),
        status=EventStatus(event.status),
        reminder_state=_reminder_state(event),
        reminder_will_be_sent=(
            event.status != "cancelled" and event.reminded_at is None and _now() < _closes(event)
        ),
        languages=[
            EventLanguageOut(
                language=code,
                title=texts[code].title,
                text=texts[code].text,
                has_audio=texts[code].audio_media_object_id is not None,
                degraded_reason=(
                    RenderingDegradedReason.TTS_SKIPPED
                    if code in given_up
                    else texts[code].degraded_reason
                ),
            )
            for code in store.LANGUAGES
        ],
        created_by=str(event.created_by),
        created_at=event.created_at,
        published_at=event.published_at,
        reminded_at=event.reminded_at,
    )


def _one(db: Session, event: Event) -> EventAdminOut:
    return _admin_out(db, event, store.texts(db, event.id))


# --- admin ---------------------------------------------------------------------------------------


@router.post("/events", response_model=EventAdminOut, status_code=201)
def create_event(
    body: EventCreate, admin: DbUser = Depends(require_admin), db: Session = Depends(get_db)
) -> EventAdminOut:
    circle_id = _circle(db, body.circle_id)
    try:
        event = store.create_event(
            db,
            created_by=admin.id,
            date=body.date,
            start_time=body.start_time,
            titles=body.titles.model_dump(),
            place=body.place,
            circle_id=circle_id,
            reminder_text=body.reminder_text,
            reminder_due_at=body.reminder_due_at,
            now=_now(),
        )
    except store.EventRefused as error:
        db.rollback()
        raise _refused(error) from None
    events_render.enqueue_render(db, event)
    db.commit()
    return _one(db, event)


# Before /events/{event_id}, or "manage" would be read as an id.
@router.get("/events/manage", response_model=EventAdminList)
def manage_events(
    start: From,
    end: To,
    _admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> EventAdminList:
    if end < start:
        raise HTTPException(status_code=422, detail="`to` is before `from`")
    rows = store.list_events(db, start, end)
    texts = _texts(db, rows)
    return EventAdminList(items=[_admin_out(db, row, texts[row.id]) for row in rows])


@router.patch("/events/{event_id}", response_model=EventAdminOut)
def change_event(
    event_id: str,
    body: EventUpdate,
    _admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> EventAdminOut:
    event = _event(db, event_id, lock=True)
    changes: dict[str, object] = {
        name: getattr(body, name) for name in body.model_fields_set - {"contract_version"}
    }
    if "titles" in changes:
        changes["titles"] = body.titles.model_dump(include=body.titles.model_fields_set)
    if "circle_id" in changes:
        changes["circle_id"] = _circle(db, body.circle_id)
    before = _audio_ids(store.texts(db, event.id))
    try:
        new_sentence = store.update_event(db, event, changes, now=_now())
    except store.EventRefused as error:
        db.rollback()
        raise _refused(error) from None
    stale: set[uuid.UUID] = set()
    if new_sentence:
        stale = _delete_unused(db, before)  # old words must never be heard against new ones
        events_render.enqueue_render(db, event)
    db.commit()
    _remove_files(stale)
    return _one(db, event)


@router.post("/events/{event_id}/publish", response_model=EventAdminOut)
def publish_event(
    event_id: str,
    body: EventPublish,
    _admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> EventAdminOut:
    event = _event(db, event_id, lock=True)
    if event.status == "draft" and events_render.render_pending(db, event):
        # Publishing now would let a voice nobody has heard arrive after the admin said yes.
        db.rollback()
        raise HTTPException(status_code=409, detail="The audio is still being made: try again soon")
    was_draft = event.status == "draft"
    try:
        store.publish(db, event, accept_missing_audio=body.accept_missing_audio, now=_now())
    except store.AudioMissing as error:
        db.rollback()
        detail = f"No audio yet for: {', '.join(error.languages)}"
        raise HTTPException(status_code=409, detail=detail) from None
    except store.EventRefused as error:
        db.rollback()
        raise _refused(error) from None
    if was_draft:
        events_reminder.enqueue_reminder(db, event)  # saved with the publishing, or neither is
    db.commit()
    return _one(db, event)


@router.post("/events/{event_id}/cancel", response_model=EventAdminOut)
def cancel_event(
    event_id: str, _admin: DbUser = Depends(require_admin), db: Session = Depends(get_db)
) -> EventAdminOut:
    event = _event(db, event_id, lock=True)
    try:
        store.cancel(db, event)
    except store.EventRefused as error:
        db.rollback()
        raise _refused(error) from None
    db.commit()
    return _one(db, event)


@router.delete("/events/{event_id}", status_code=204)
def delete_event(
    event_id: str, _admin: DbUser = Depends(require_admin), db: Session = Depends(get_db)
) -> Response:
    event = _event(db, event_id, lock=True)
    audio = _audio_ids(store.texts(db, event.id))
    try:
        store.delete_draft(db, event)
    except store.EventRefused as error:
        db.rollback()
        raise _refused(error) from None
    unused = _delete_unused(db, audio)
    db.commit()
    _remove_files(unused)
    return Response(status_code=204)


def _audio_response(db: Session, media_id: uuid.UUID | None, missing: str) -> Response:
    media = None if media_id is None else db.get(MediaObject, media_id)
    data = None if media is None else get_media_storage().get(str(media.id))
    if data is None:
        raise HTTPException(status_code=404, detail=missing)
    return Response(content=data, media_type=_AUDIO_TYPES.get(media.format, "audio/wav"))


@router.get("/events/{event_id}/renderings/{language}/audio")
def preview_audio(
    event_id: str,
    language: str,
    _admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Response:
    row = store.texts(db, _event(db, event_id).id).get(language)
    return _audio_response(
        db, None if row is None else row.audio_media_object_id, "No audio for this language"
    )


# --- what a reader sees --------------------------------------------------------------------------


def _reader(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> DbUser:
    row = db.get(DbUser, _uuid(user.id, HTTPException(status_code=401, detail="Invalid token")))
    if row is None:
        raise HTTPException(status_code=401, detail="Invalid token")
    return row


def _visible(db: Session, reader: DbUser, event_id: str) -> Event:
    event = _event(db, event_id)
    if event.status == "draft":
        raise _NOT_FOUND
    if event.circle_id is not None:
        member = db.scalar(
            select(Membership.user_id).where(
                Membership.circle_id == event.circle_id, Membership.user_id == reader.id
            )
        )
        if member is None:
            raise _NOT_FOUND
    return event


def _reminder_is_up(event: Event) -> bool:
    """From when it is due to the end of the event's day; a cancelled event has none."""
    return event.status == "published" and event.reminder_due_at <= _now() < event_over_at(
        event.date
    )


def _reader_out(event: Event, texts: dict[str, EventText], reader: DbUser) -> EventOut:
    language = store.reader_language(reader.preferred_language)
    reminder = None
    if _reminder_is_up(event):
        words = store.words_for(texts, language)
        reminder = EventReminderOut(
            text=words.text,
            language=words.language,
            translated=words.language != "en",
            has_audio=words.audio_media_object_id is not None and reader.tts_on is not False,
        )
    return EventOut(
        id=str(event.id),
        date=event.date,
        start_time=event.start_time,
        title=texts[language].title or texts["en"].title,
        place=event.place,
        status=EventStatus(event.status),
        reminder=reminder,
    )


@router.get("/events", response_model=EventList)
def list_events(
    start: From,
    end: To,
    reader: DbUser = Depends(_reader),
    db: Session = Depends(get_db),
) -> EventList:
    if end < start or end - start >= timedelta(days=MAX_LIST_DAYS):
        raise HTTPException(status_code=422, detail=f"Ask for 1 to {MAX_LIST_DAYS} days")
    rows = store.visible_events(db, reader.id, start, end)
    texts = _texts(db, rows)
    return EventList(items=[_reader_out(row, texts[row.id], reader) for row in rows])


@router.get("/events/{event_id}", response_model=EventOut)
def read_event(
    event_id: str, reader: DbUser = Depends(_reader), db: Session = Depends(get_db)
) -> EventOut:
    event = _visible(db, reader, event_id)
    return _reader_out(event, store.texts(db, event.id), reader)


@router.get("/events/{event_id}/audio")
def read_audio(
    event_id: str, reader: DbUser = Depends(_reader), db: Session = Depends(get_db)
) -> Response:
    """The reminder's sound for this reader: 404 when there is none to play (not due yet, over,
    speech turned off, or none in their language; English has none)."""
    event = _visible(db, reader, event_id)
    media_id = None
    if _reminder_is_up(event) and reader.tts_on is not False:
        language = store.reader_language(reader.preferred_language)
        media_id = store.words_for(store.texts(db, event.id), language).audio_media_object_id
    return _audio_response(db, media_id, "No reminder to play")

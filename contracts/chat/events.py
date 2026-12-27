"""The festival and event calendar (Week 14; OPEN_QUESTIONS 62-70).

    POST   /events                    admin   EventCreate -> EventAdminOut (201, a draft)
    GET    /events/manage?from=&to=   admin   -> EventAdminList (every state)
    PATCH  /events/{id}               admin   EventUpdate -> EventAdminOut
    POST   /events/{id}/publish       admin   EventPublish -> EventAdminOut
    POST   /events/{id}/cancel        admin   -> EventAdminOut
    DELETE /events/{id}               admin   -> 204 (never-published drafts only)
    GET    /events/{id}/renderings/{language}/audio   admin   -> the preview audio
    GET    /events?from=&to=          anyone signed in   -> EventList (at most 62 days)
    GET    /events/{id}               anyone signed in   -> EventOut
    GET    /events/{id}/audio         anyone signed in   -> this reader's spoken reminder

The elder page is `/calendar`, never `/events`: the proxy sends `/events*` to the gateway.

**An event** is one date, with an optional start time and place; there is no yearly repeat, because
most festivals follow the lunar calendar, so each year's is entered by hand. Dates and times are
Asia/Kolkata. It is for everyone, or for one circle (then only its members see it or are reminded).
Titles are typed per language (English required) and never machine-translated; a missing one falls
back to English. The spoken reminder is one short ENGLISH sentence written by the admin, which the
render service translates and speaks, so the admin reads and listens to every language before
publishing. There is one reminder per event, by default at 6 pm the day before.

**States.** `draft` is never seen or sent. `published` is seen. Changing a published event returns
it to `draft` until it is published again. `cancelled` stays visible, marked. Once the reminder has
gone out the event can only be cancelled.

**Status codes** (the mock enforces the same):
- admin routes: 401 no signed token, 403 not a site admin; 404 an unknown event or circle; 422 a bad
  body, or a reminder time after the event's day is over;
- `PATCH`: 409 if the event is cancelled or its reminder has been sent;
- publish: 409 if cancelled, or if Telugu or Hindi audio is missing and `accept_missing_audio` is
  false; publishing a published event changes nothing;
- cancel: 409 for a draft that was never published (delete it); cancelling twice changes nothing;
- delete: 409 unless it is a draft that was never published (cancel it, so it does not vanish);
- elder routes: 401 not signed in; 404 for a draft, another circle's event, or an unknown id; 422 a
  range over 62 days or ending before it starts. `/audio` is 404 whenever there is no reminder to
  play (not due yet, over, or no audio in this language; English has none).

**The sending window.** A reminder can be sent from its time until the midnight that ends that day
in India, and never after the event is over (`reminder_window_closes_at`): "tomorrow" is false the
next morning. A time already past is accepted; `EventAdminOut.reminder_will_be_sent` says whether
it can still go out (for a draft: if it is published now).

`EventOut.reminder` is null until the reminder is due and after the event's day is over, because its
words may say "tomorrow".
"""

from __future__ import annotations

from datetime import date as Date
from datetime import datetime, time, timedelta, timezone
from enum import Enum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, StrictBool, field_validator, model_validator

from contracts.chat.common import VersionedModel
from contracts.chat.renderings import RenderingDegradedReason

MAX_TITLE_LENGTH = 120
MAX_PLACE_LENGTH = 120
MAX_REMINDER_LENGTH = 300
MAX_LIST_DAYS = 62
DEFAULT_REMINDER_HOUR = 18

# Asia/Kolkata: a fixed offset, with no daylight saving.
IST = timezone(timedelta(hours=5, minutes=30), "IST")

EventLanguage = Literal["en", "te", "hi"]


def default_reminder_due_at(day: Date) -> datetime:
    """6 pm in India the day before the event, which is before the usual quiet hours."""
    return datetime.combine(day - timedelta(days=1), time(DEFAULT_REMINDER_HOUR), tzinfo=IST)


def event_over_at(day: Date) -> datetime:
    """The midnight (in India) that ends the event's day."""
    return datetime.combine(day + timedelta(days=1), time(0), tzinfo=IST)


def reminder_window_closes_at(due_at: datetime, day: Date) -> datetime:
    """The midnight (IST) ending the reminder's own day, or the event's day if that is sooner."""
    return min(event_over_at(due_at.astimezone(IST).date()), event_over_at(day))


class EventStatus(str, Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    CANCELLED = "cancelled"


class ReminderState(str, Enum):
    """`missed`: its time passed and it was not sent (published too late, or sending failed)."""

    NOT_SCHEDULED = "not_scheduled"
    SCHEDULED = "scheduled"
    SENT = "sent"
    MISSED = "missed"


def _trimmed(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def _blank_is_none(value: object) -> object:
    value = _trimmed(value)
    return None if value == "" else value


class EventTitles(BaseModel):
    """What the admin typed, per language. Never machine-translated."""

    en: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    te: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    hi: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)

    _en = field_validator("en", mode="before")(_trimmed)
    _others = field_validator("te", "hi", mode="before")(_blank_is_none)


class EventTitlesUpdate(BaseModel):
    """The titles of a patch: a language left out is unchanged; `te` or `hi` as null is removed."""

    en: str | None = Field(default=None, min_length=1, max_length=MAX_TITLE_LENGTH)
    te: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    hi: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)

    _en = field_validator("en", mode="before")(_trimmed)
    _others = field_validator("te", "hi", mode="before")(_blank_is_none)

    @model_validator(mode="after")
    def _english_stays(self) -> EventTitlesUpdate:
        if "en" in self.model_fields_set and self.en is None:
            raise ValueError("the English title cannot be removed")
        return self


class EventCreate(VersionedModel):
    """Request body for `POST /events`."""

    date: Date
    start_time: time | None = None
    titles: EventTitles
    place: str | None = Field(default=None, max_length=MAX_PLACE_LENGTH)
    circle_id: str | None = Field(default=None, description="Null: for everyone.")
    reminder_text: str = Field(min_length=1, max_length=MAX_REMINDER_LENGTH)
    reminder_due_at: AwareDatetime | None = Field(
        default=None, description="Null: 6 pm the day before."
    )

    _text = field_validator("reminder_text", mode="before")(_trimmed)
    _place = field_validator("place", "circle_id", mode="before")(_blank_is_none)


class EventUpdate(VersionedModel):
    """Body of `PATCH /events/{id}`: a field left out is unchanged, null clears it. `date`, `titles`
    and `reminder_text` cannot be cleared. Clearing `reminder_due_at` returns it to 6 pm the day
    before. Read `model_fields_set` to tell the two apart, and never send a dump of unset fields."""

    date: Date | None = None
    start_time: time | None = None
    titles: EventTitlesUpdate | None = None
    place: str | None = Field(default=None, max_length=MAX_PLACE_LENGTH)
    circle_id: str | None = None
    reminder_text: str | None = Field(default=None, min_length=1, max_length=MAX_REMINDER_LENGTH)
    reminder_due_at: AwareDatetime | None = None

    _text = field_validator("reminder_text", mode="before")(_trimmed)
    _place = field_validator("place", "circle_id", mode="before")(_blank_is_none)

    @model_validator(mode="after")
    def _required_things_stay(self) -> EventUpdate:
        for name in ("date", "titles", "reminder_text"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be cleared")
        return self


class EventPublish(VersionedModel):
    """Body of `POST /events/{id}/publish`."""

    accept_missing_audio: StrictBool = False


class EventLanguageOut(BaseModel):
    """One language of an event, as the admin checks it before publishing."""

    language: EventLanguage
    title: str | None = Field(description="What was typed; null shows the English one.")
    text: str | None = Field(description="The reminder in this language; null if not made yet.")
    has_audio: bool
    degraded_reason: RenderingDegradedReason | None = Field(
        default=None, description="Why something is missing. English is `text_only`."
    )


class EventAdminOut(VersionedModel):
    """An event as a site admin sees it."""

    id: str
    date: Date
    start_time: time | None
    titles: EventTitles
    place: str | None
    circle_id: str | None
    reminder_text: str
    reminder_due_at: AwareDatetime
    status: EventStatus
    reminder_state: ReminderState
    reminder_will_be_sent: bool = Field(
        description="Still to go out: not sent, not cancelled, and its window has not closed. A "
        "draft has to be published first."
    )
    languages: list[EventLanguageOut]
    created_by: str
    created_at: datetime
    published_at: datetime | None = None
    reminded_at: datetime | None = None


class EventAdminList(VersionedModel):
    """Response for `GET /events/manage`, oldest date first."""

    items: list[EventAdminOut]


class EventReminderOut(BaseModel):
    """The reminder as one reader gets it; `translated` is False if `text` is the English source."""

    text: str
    language: str
    translated: bool
    has_audio: bool


class EventOut(VersionedModel):
    """An event as an elder sees it. Never a draft."""

    id: str
    date: Date
    start_time: time | None = None
    title: str = Field(description="In the reader's language, or English if none was typed.")
    place: str | None = None
    status: EventStatus
    reminder: EventReminderOut | None = None

    @field_validator("status")
    @classmethod
    def _never_a_draft(cls, value: EventStatus) -> EventStatus:
        if value is EventStatus.DRAFT:
            raise ValueError("a draft is never shown")
        return value


class EventList(VersionedModel):
    """Response for `GET /events`, by date, then start time (all-day first)."""

    items: list[EventOut]

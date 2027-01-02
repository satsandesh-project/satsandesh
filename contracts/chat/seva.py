"""
The Seva Board: volunteers sign up for shifts, and coordinators see who is coming.

A **sheet** has titles and may belong to a circle; a **shift** on it has a time, a place and a
capacity; a **signup** is one person on one shift.

**Coordinator.** For a circle's sheet: that circle's admins and moderators, and site admins. For a
sheet with no circle (for everyone): site admins only.

**Who sees what.** A sheet with no circle is seen by anyone signed in; a circle's sheet by its
members and by site admins. Anything else is 404, the same as an unknown id.

Coordinator routes (403 for someone who can see the sheet but does not coordinate it):

    POST   /seva/sheets                  SevaSheetCreate -> SevaSheetSaved (201)
    GET    /seva/sheets                  -> SevaSheetList (the caller's sheets, newest first)
    PATCH  /seva/sheets/{id}             SevaSheetPatch -> SevaSheetSaved
    POST   /seva/sheets/{id}/shifts      SevaShiftCreate -> SevaShiftSaved (201)
    GET    /seva/sheets/{id}/shifts      -> SevaShiftList (earliest first)
    PATCH  /seva/shifts/{id}             SevaShiftPatch -> SevaShiftSaved
    GET    /seva/shifts/{id}/signups     -> SevaAttendeeList (who is coming, first signed up first)

    POST   /seva/sheets/{id}/cancel      SevaCancel (optional) -> SevaSheetSaved
    POST   /seva/shifts/{id}/cancel      SevaCancel (optional) -> SevaShiftSaved

Anyone signed in:

    GET    /seva/shifts                  -> SevaElderList (not started or cancelled, earliest first)
    POST   /seva/shifts/{id}/signup      SevaSignupCreate (optional) -> SevaSignupSaved
    DELETE /seva/shifts/{id}/signup      -> 204 (the caller)
    DELETE /seva/shifts/{id}/signups/{user_id}  -> 204 (that person, or a coordinator)

A signup is for the caller. A coordinator may send `user_id` to sign another person up; anyone
else who sends one gets 403.

A new signup is refused with 409 "The shift is cancelled", "The shift has started" or "The shift is
full". Signing up twice changes nothing and answers the first signup, even when the shift has since
filled, started or been cancelled. Cancelling a signup stays allowed then too. Cancelling what is
not there is 204.

Cancelling a sheet or a shift cannot be undone; doing it twice changes nothing. A cancelled item
stays in the coordinator routes with `cancelled` true and its signups are kept, but its shifts leave
the elder list and take no new signups. Cancelling a sheet covers all its shifts without changing
their own `cancelled`.

`sheet_id` and `circle_id` are fixed once made: a patch naming either is 422. A patch that would
leave a shift ending at or before its start is 422, and one that lowers `capacity` below the number
signed up is 409.

A shift's reminder is `reminder_minutes_before` its start; sending it is not part of this contract.

Titles are keyed by a bare language subtag (`te`, `hi`, `en`): see LANGUAGE_PATTERN.
"""

from __future__ import annotations

import re

from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

from contracts.chat.common import VersionedModel
from contracts.chat.renderings import LANGUAGE_PATTERN

MAX_SEVA_TITLE_CHARS = 120
MAX_SEVA_PLACE_CHARS = 200
MAX_SHIFT_CAPACITY = 500
DEFAULT_REMINDER_MINUTES = 60
MAX_SEVA_REASON_CHARS = 200
MAX_REMINDER_MINUTES = 7 * 24 * 60

# The audit log's action names.
AUDIT_SEVA_SHEET_CREATE = "seva.sheet.create"
AUDIT_SEVA_SHEET_PATCH = "seva.sheet.patch"
AUDIT_SEVA_SHEET_CANCEL = "seva.sheet.cancel"
AUDIT_SEVA_SHIFT_CREATE = "seva.shift.create"
AUDIT_SEVA_SHIFT_PATCH = "seva.shift.patch"
AUDIT_SEVA_SHIFT_CANCEL = "seva.shift.cancel"
AUDIT_SEVA_SIGNUP_COORDINATOR_ADD = "seva.signup.coordinator_add"
AUDIT_SEVA_SIGNUP_COORDINATOR_REMOVE = "seva.signup.coordinator_remove"
SEVA_AUDIT_ACTIONS = (
    AUDIT_SEVA_SHEET_CREATE,
    AUDIT_SEVA_SHEET_PATCH,
    AUDIT_SEVA_SHEET_CANCEL,
    AUDIT_SEVA_SHIFT_CREATE,
    AUDIT_SEVA_SHIFT_PATCH,
    AUDIT_SEVA_SHIFT_CANCEL,
    AUDIT_SEVA_SIGNUP_COORDINATOR_ADD,
    AUDIT_SEVA_SIGNUP_COORDINATOR_REMOVE,
)


def _clean(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


def _clean_titles(titles: dict[str, str]) -> dict[str, str]:
    if not titles:
        raise ValueError("at least one title is needed")
    if not all(re.fullmatch(LANGUAGE_PATTERN, language) for language in titles):
        raise ValueError("titles are keyed by a language code such as te, hi or en")
    cleaned = {language: _clean(title) for language, title in titles.items()}
    if any(len(title) > MAX_SEVA_TITLE_CHARS for title in cleaned.values()):
        raise ValueError(f"a title is at most {MAX_SEVA_TITLE_CHARS} characters")
    return cleaned


def _ends_after_start(starts_at: AwareDatetime, ends_at: AwareDatetime) -> None:
    if ends_at <= starts_at:
        raise ValueError("ends_at must be after starts_at")


def _refuse_fixed(cls: type, data: object) -> object:
    if isinstance(data, dict) and (
        sent := [name for name in ("sheet_id", "circle_id") if name in data]
    ):
        raise ValueError(f"{', '.join(sent)} cannot be changed")
    return data


class SevaSheet(BaseModel):
    id: str
    titles: dict[str, str]
    circle_id: str | None = None
    created_by: str
    created_at: AwareDatetime
    updated_at: AwareDatetime
    cancelled: bool = False

    _titles = field_validator("titles")(_clean_titles)


class SevaShift(BaseModel):
    id: str
    sheet_id: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    place: str = Field(min_length=1, max_length=MAX_SEVA_PLACE_CHARS)
    capacity: int = Field(ge=1, le=MAX_SHIFT_CAPACITY)
    reminder_minutes_before: int = Field(
        default=DEFAULT_REMINDER_MINUTES, ge=1, le=MAX_REMINDER_MINUTES
    )
    cancelled: bool = False

    @model_validator(mode="after")
    def _times_in_order(self) -> SevaShift:
        _ends_after_start(self.starts_at, self.ends_at)
        return self


class SevaSignup(BaseModel):
    shift_id: str
    user_id: str
    signed_up_at: AwareDatetime


class SevaAttendee(SevaSignup):
    """A signup as a coordinator sees it, with the person's name."""

    name: str


class SevaSheetCreate(VersionedModel):
    """Request body for `POST /seva/sheets`. `circle_id` null means for everyone."""

    titles: dict[str, str]
    circle_id: str | None = Field(default=None, min_length=1)

    _titles = field_validator("titles")(_clean_titles)


class SevaSheetPatch(VersionedModel):
    """Request body for `PATCH /seva/sheets/{id}`. `titles` replaces all the titles."""

    titles: dict[str, str] | None = None

    _fixed = model_validator(mode="before")(classmethod(_refuse_fixed))

    @field_validator("titles")
    @classmethod
    def _titles_if_sent(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        return None if value is None else _clean_titles(value)


class SevaShiftCreate(VersionedModel):
    """Request body for `POST /seva/sheets/{id}/shifts`; the sheet comes from the path."""

    starts_at: AwareDatetime
    ends_at: AwareDatetime
    place: str = Field(max_length=MAX_SEVA_PLACE_CHARS)
    capacity: int = Field(ge=1, le=MAX_SHIFT_CAPACITY)
    reminder_minutes_before: int = Field(
        default=DEFAULT_REMINDER_MINUTES, ge=1, le=MAX_REMINDER_MINUTES
    )

    _place = field_validator("place")(_clean)

    @model_validator(mode="after")
    def _times_in_order(self) -> SevaShiftCreate:
        _ends_after_start(self.starts_at, self.ends_at)
        return self


class SevaShiftPatch(VersionedModel):
    """Request body for `PATCH /seva/shifts/{id}`: only the fields sent change. The order of the
    two times is checked against the shift being changed, so it is the server's to check."""

    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    place: str | None = Field(default=None, max_length=MAX_SEVA_PLACE_CHARS)
    capacity: int | None = Field(default=None, ge=1, le=MAX_SHIFT_CAPACITY)
    reminder_minutes_before: int | None = Field(default=None, ge=1, le=MAX_REMINDER_MINUTES)

    _fixed = model_validator(mode="before")(classmethod(_refuse_fixed))

    @field_validator("place")
    @classmethod
    def _place_if_sent(cls, value: str | None) -> str | None:
        return None if value is None else _clean(value)


class SevaCancel(VersionedModel):
    """Optional body of the two cancel routes. `reason` is for the audit log only."""

    reason: str | None = Field(default=None, max_length=MAX_SEVA_REASON_CHARS)


class SevaSignupCreate(VersionedModel):
    """Optional body of `POST /seva/shifts/{id}/signup`. `user_id` is for coordinators only."""

    user_id: str | None = Field(default=None, min_length=1)


class SevaSheetSaved(VersionedModel):
    sheet: SevaSheet


class SevaSheetList(VersionedModel):
    items: list[SevaSheet]


class SevaShiftSaved(VersionedModel):
    shift: SevaShift


class SevaShiftList(VersionedModel):
    items: list[SevaShift]


class SevaSignupSaved(VersionedModel):
    signup: SevaSignup


class SevaAttendeeList(VersionedModel):
    """Response for `GET /seva/shifts/{id}/signups`."""

    items: list[SevaAttendee]


class SevaElderShift(BaseModel):
    """A shift as a volunteer sees it: how many places are left, never who else is coming."""

    id: str
    sheet_id: str
    titles: dict[str, str]
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    place: str
    places_left: int = Field(ge=0)
    signed_up: bool

    _titles = field_validator("titles")(_clean_titles)


class SevaElderList(VersionedModel):
    """Response for `GET /seva/shifts`."""

    items: list[SevaElderShift]

"""
The well-being check-in and the sadhana (japa) counter.

**Check-in.** An elder taps "I am fine" once a day. If the deadline passes without a tap, the
people they named, and who said yes, are alerted once. **Dates and times are the elder's local
ones**; the gateway says which time zone field it uses (DECISIONS.md).

**Contacts.** An elder names up to MAX_CHECKIN_CONTACTS existing users. Only the named person can
accept or decline; either side can remove. Only an accepted contact is ever alerted.

**Japa counter.** Private: the owner alone can read it, and it compares nobody with anybody.

Anyone signed in, about themselves:

    GET    /checkin/settings                -> CheckinSettings
    PATCH  /checkin/settings                CheckinSettingsPatch -> CheckinSettings
    POST   /checkin                         -> CheckinDay (today's tap; no body)
    GET    /checkin/today                   -> CheckinDay
    GET    /checkin/contacts                -> CheckinContactList (mine, and those naming me)
    POST   /checkin/contacts                CheckinContactCreate -> CheckinContactSaved
    DELETE /checkin/contacts/{id}           -> 204 (either side)
    POST   /japa                            JapaAdd -> JapaDay
    GET    /japa/today                      -> JapaDay
    GET    /japa/summary                    -> JapaSummary

The named person:

    POST   /checkin/contacts/{id}/accept    -> CheckinContactSaved
    POST   /checkin/contacts/{id}/decline   -> CheckinContactSaved
    GET    /checkin/alerts                  -> CheckinAlertList (newest first)
    POST   /checkin/alerts/{id}/acknowledge -> CheckinAlertSaved

Another person's data is 403, an unknown id 404. Enabling the check-in without an accepted contact
is 409 "Choose a person who has said yes first"; disabling it always works. No route gives anyone
another person's check-in history: a contact sees only the alerts sent to them.
"""

from __future__ import annotations

from datetime import date
from enum import Enum

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from contracts.chat.common import VersionedModel

MAX_CHECKIN_CONTACTS = 3
DEFAULT_DEADLINE = "11:00"
# Ten malas of 108 in one request.
MAX_JAPA_PER_REQUEST = 1080
_LOCAL_TIME = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"


class CheckinSettings(VersionedModel):
    enabled: bool = False
    deadline_local_time: str = Field(default=DEFAULT_DEADLINE, pattern=_LOCAL_TIME)


class CheckinSettingsPatch(VersionedModel):
    """Request body for `PATCH /checkin/settings`: only the fields sent change."""

    enabled: bool | None = None
    deadline_local_time: str | None = Field(default=None, pattern=_LOCAL_TIME)


class CheckinDay(VersionedModel):
    """One day of the caller's own check-in."""

    local_date: date
    checked_in: bool
    at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _time_iff_checked_in(self) -> CheckinDay:
        if self.checked_in != (self.at is not None):
            raise ValueError("at is set exactly when checked_in is")
        return self


class CheckinContactStatus(str, Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"


class CheckinContact(BaseModel):
    """`elder_id` chose `contact_id`."""

    id: str
    elder_id: str
    elder_name: str
    contact_id: str
    contact_name: str
    status: CheckinContactStatus
    created_at: AwareDatetime


class CheckinContactCreate(VersionedModel):
    """Request body for `POST /checkin/contacts`."""

    user_id: str = Field(min_length=1)


class CheckinContactSaved(VersionedModel):
    contact: CheckinContact


class CheckinContactList(VersionedModel):
    mine: list[CheckinContact]
    naming_me: list[CheckinContact]


class CheckinAlert(BaseModel):
    """A missed check-in. At most one per elder per date."""

    id: str
    elder_id: str
    elder_name: str
    local_date: date
    contact_ids: list[str] = Field(min_length=1, max_length=MAX_CHECKIN_CONTACTS)
    created_at: AwareDatetime
    acknowledged_by: list[str] = Field(default_factory=list)


class CheckinAlertSaved(VersionedModel):
    alert: CheckinAlert


class CheckinAlertList(VersionedModel):
    items: list[CheckinAlert]


class JapaAdd(VersionedModel):
    """Request body for `POST /japa`: repetitions to add to today."""

    count: int = Field(ge=1, le=MAX_JAPA_PER_REQUEST, strict=True)


class JapaDay(VersionedModel):
    """The caller's own count for one local date."""

    local_date: date
    count: int = Field(ge=0)


class JapaSummary(VersionedModel):
    """The caller's own counts. The week begins on Monday."""

    today: int = Field(ge=0)
    this_week: int = Field(ge=0)
    all_time: int = Field(ge=0)

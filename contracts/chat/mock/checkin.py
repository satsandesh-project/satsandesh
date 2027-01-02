"""
The check-in and japa counter in the mock chat gateway: the rules of contracts/chat/checkin.py.
In-memory.

Who is calling is `X-Mock-User-Id`; "signed in" is any `Authorization: Bearer ...` header or any
`X-Mock-Role`. No role opens another person's data. A person "exists" if made with
`POST /admin/users`.

The mock has no time zones (local time is UTC) and no job: a missed check-in becomes an alert when
a contact next reads `GET /checkin/alerts` after the deadline. Tests move time with `_now`.
"""

import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Response

from contracts.chat.checkin import (
    MAX_CHECKIN_CONTACTS,
    CheckinAlert,
    CheckinAlertList,
    CheckinAlertSaved,
    CheckinContact,
    CheckinContactCreate,
    CheckinContactList,
    CheckinContactSaved,
    CheckinContactStatus,
    CheckinDay,
    CheckinSettings,
    CheckinSettingsPatch,
    JapaAdd,
    JapaDay,
    JapaSummary,
)
from contracts.chat.mock import admin_org as mock_admin

router = APIRouter(tags=["checkin"])

_settings: dict[str, CheckinSettings] = {}
_taps: dict[tuple[str, date], datetime] = {}
_contacts: dict[str, CheckinContact] = {}
# One per elder per date: the key is what the gateway's unique constraint would be.
_alerts: dict[tuple[str, date], CheckinAlert] = {}
_japa: dict[tuple[str, date], int] = {}


def reset() -> None:
    for store in (_settings, _taps, _contacts, _alerts, _japa):
        store.clear()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _caller(
    authorization: str | None = Header(default=None),
    x_mock_role: str | None = Header(default=None),
    x_mock_user_id: str = Header(default="mock-user-1"),
) -> str:
    scheme, _, token = (authorization or "").partition(" ")
    if not x_mock_role and not (scheme.lower() == "bearer" and token.strip()):
        raise HTTPException(status_code=401, detail="Not authenticated")
    return x_mock_user_id


def _name(user_id: str) -> str:
    user = mock_admin._users.get(user_id)
    return user.name if user is not None else "Unknown"


def _accepted(elder_id: str) -> list[str]:
    return [
        c.contact_id
        for c in _contacts.values()
        if c.elder_id == elder_id and c.status is CheckinContactStatus.ACCEPTED
    ]


def _active(elder_id: str) -> int:
    """Contacts that take one of the three places: a declined one does not."""
    return sum(
        c.elder_id == elder_id and c.status is not CheckinContactStatus.DECLINED
        for c in _contacts.values()
    )


def _too_many() -> HTTPException:
    detail = f"You can name at most {MAX_CHECKIN_CONTACTS} people"
    return HTTPException(status_code=409, detail=detail)


@router.get("/checkin/settings", response_model=CheckinSettings)
def read_settings(caller: str = Depends(_caller)) -> CheckinSettings:
    return _settings.get(caller, CheckinSettings())


@router.patch("/checkin/settings", response_model=CheckinSettings)
def patch_settings(body: CheckinSettingsPatch, caller: str = Depends(_caller)) -> CheckinSettings:
    if body.enabled and not _accepted(caller):
        raise HTTPException(status_code=409, detail="Choose a person who has said yes first")
    changes = body.model_dump(exclude={"contract_version"}, exclude_none=True)
    _settings[caller] = _settings.get(caller, CheckinSettings()).model_copy(update=changes)
    return _settings[caller]


def _day(user_id: str) -> CheckinDay:
    today = _now().date()
    at = _taps.get((user_id, today))
    return CheckinDay(local_date=today, checked_in=at is not None, at=at)


@router.post("/checkin", response_model=CheckinDay)
def check_in(caller: str = Depends(_caller)) -> CheckinDay:
    now = _now()
    _taps.setdefault((caller, now.date()), now)
    return _day(caller)


@router.get("/checkin/today", response_model=CheckinDay)
def today(caller: str = Depends(_caller)) -> CheckinDay:
    return _day(caller)


@router.get("/checkin/contacts", response_model=CheckinContactList)
def list_contacts(caller: str = Depends(_caller)) -> CheckinContactList:
    return CheckinContactList(
        mine=[c for c in _contacts.values() if c.elder_id == caller],
        naming_me=[c for c in _contacts.values() if c.contact_id == caller],
    )


@router.post("/checkin/contacts", response_model=CheckinContactSaved, status_code=201)
def add_contact(
    body: CheckinContactCreate, response: Response, caller: str = Depends(_caller)
) -> CheckinContactSaved:
    if body.user_id == caller:
        raise HTTPException(status_code=422, detail="Choose someone other than yourself")
    if body.user_id not in mock_admin._users:
        raise HTTPException(status_code=404, detail="Person not found")
    for contact in _contacts.values():
        if (contact.elder_id, contact.contact_id) == (caller, body.user_id):
            response.status_code = 200  # already named: nothing changes
            return CheckinContactSaved(contact=contact)
    if _active(caller) >= MAX_CHECKIN_CONTACTS:
        raise _too_many()
    contact = CheckinContact(
        id=str(uuid.uuid4()),
        elder_id=caller,
        elder_name=_name(caller),
        contact_id=body.user_id,
        contact_name=_name(body.user_id),
        status=CheckinContactStatus.PENDING,
        created_at=_now(),
    )
    _contacts[contact.id] = contact
    return CheckinContactSaved(contact=contact)


def _find_contact(contact_id: str) -> CheckinContact:
    contact = _contacts.get(contact_id)
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found")
    return contact


def _decide(contact_id: str, caller: str, status: CheckinContactStatus) -> CheckinContactSaved:
    contact = _find_contact(contact_id)
    if contact.contact_id != caller:
        raise HTTPException(status_code=403, detail="Only the person named can answer")
    takes_a_place_again = (
        contact.status is CheckinContactStatus.DECLINED and status is CheckinContactStatus.ACCEPTED
    )
    if takes_a_place_again and _active(contact.elder_id) >= MAX_CHECKIN_CONTACTS:
        raise _too_many()
    _contacts[contact_id] = contact.model_copy(update={"status": status})
    return CheckinContactSaved(contact=_contacts[contact_id])


@router.post("/checkin/contacts/{contact_id}/accept", response_model=CheckinContactSaved)
def accept(contact_id: str, caller: str = Depends(_caller)) -> CheckinContactSaved:
    return _decide(contact_id, caller, CheckinContactStatus.ACCEPTED)


@router.post("/checkin/contacts/{contact_id}/decline", response_model=CheckinContactSaved)
def decline(contact_id: str, caller: str = Depends(_caller)) -> CheckinContactSaved:
    return _decide(contact_id, caller, CheckinContactStatus.DECLINED)


@router.delete("/checkin/contacts/{contact_id}", status_code=204)
def remove_contact(contact_id: str, caller: str = Depends(_caller)) -> Response:
    contact = _find_contact(contact_id)
    if caller not in (contact.elder_id, contact.contact_id):
        raise HTTPException(status_code=403, detail="Not yours to remove")
    del _contacts[contact_id]
    return Response(status_code=204)


def _raise_missed(elder_id: str) -> None:
    """Today's alert for an elder past the deadline with no tap, unless there already is one."""
    settings, now = _settings.get(elder_id), _now()
    key = (elder_id, now.date())
    if settings is None or not settings.enabled or key in _alerts or key in _taps:
        return
    notified = _accepted(elder_id)
    if not notified or now.strftime("%H:%M") < settings.deadline_local_time:
        return
    _alerts[key] = CheckinAlert(
        id=str(uuid.uuid4()),
        elder_id=elder_id,
        elder_name=_name(elder_id),
        local_date=key[1],
        contact_ids=notified,
        created_at=now,
    )


def _may_see(alert: CheckinAlert, caller: str) -> bool:
    """Told about it, and still that elder's accepted contact."""
    return caller in alert.contact_ids and caller in _accepted(alert.elder_id)


@router.get("/checkin/alerts", response_model=CheckinAlertList)
def list_alerts(caller: str = Depends(_caller)) -> CheckinAlertList:
    for elder_id in list(_settings):
        if caller in _accepted(elder_id):
            _raise_missed(elder_id)
    mine = [a for a in _alerts.values() if _may_see(a, caller)]
    return CheckinAlertList(items=sorted(mine, key=lambda a: a.created_at, reverse=True))


@router.post("/checkin/alerts/{alert_id}/acknowledge", response_model=CheckinAlertSaved)
def acknowledge(alert_id: str, caller: str = Depends(_caller)) -> CheckinAlertSaved:
    key = next((k for k, a in _alerts.items() if a.id == alert_id), None)
    if key is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    alert = _alerts[key]
    if not _may_see(alert, caller):
        raise HTTPException(status_code=403, detail="Not your alert")
    if caller not in alert.acknowledged_by:
        alert = alert.model_copy(update={"acknowledged_by": [*alert.acknowledged_by, caller]})
        _alerts[key] = alert
    return CheckinAlertSaved(alert=alert)


def _japa_day(user_id: str) -> JapaDay:
    today = _now().date()
    return JapaDay(local_date=today, count=_japa.get((user_id, today), 0))


@router.post("/japa", response_model=JapaDay)
def add_japa(body: JapaAdd, caller: str = Depends(_caller)) -> JapaDay:
    key = (caller, _now().date())
    _japa[key] = _japa.get(key, 0) + body.count
    return _japa_day(caller)


@router.get("/japa/today", response_model=JapaDay)
def japa_today(caller: str = Depends(_caller)) -> JapaDay:
    return _japa_day(caller)


@router.get("/japa/summary", response_model=JapaSummary)
def japa_summary(caller: str = Depends(_caller)) -> JapaSummary:
    today = _now().date()
    monday = today - timedelta(days=today.weekday())
    mine = {day: count for (user, day), count in _japa.items() if user == caller}
    return JapaSummary(
        today=mine.get(today, 0),
        this_week=sum(count for day, count in mine.items() if day >= monday),
        all_time=sum(mine.values()),
    )

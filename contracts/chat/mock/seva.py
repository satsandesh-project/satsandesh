"""
The Seva Board in the mock chat gateway: the rules of contracts/chat/seva.py. It sends no
reminders. In-memory.

"Signed in" means any `Authorization: Bearer ...` header (the token is not checked) or any
`X-Mock-Role`. Who is calling is `X-Mock-User-Id`; `X-Mock-Role: admin` is a site admin. Circle
roles come from the main mock's memberships.
"""

import uuid
from datetime import datetime, timezone
from typing import NamedTuple

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import ValidationError

from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.seva import (
    SevaAttendee,
    SevaAttendeeList,
    SevaCancel,
    SevaElderList,
    SevaElderShift,
    SevaSheet,
    SevaSheetCreate,
    SevaSheetList,
    SevaSheetPatch,
    SevaSheetSaved,
    SevaShift,
    SevaShiftCreate,
    SevaShiftList,
    SevaShiftPatch,
    SevaShiftSaved,
    SevaSignup,
    SevaSignupCreate,
    SevaSignupSaved,
)

router = APIRouter(prefix="/seva", tags=["seva"])

_sheets: dict[str, SevaSheet] = {}
_shifts: dict[str, SevaShift] = {}
# shift id -> user id -> signup, in the order people signed up
_signups: dict[str, dict[str, SevaSignup]] = {}


def reset() -> None:
    _sheets.clear()
    _shifts.clear()
    _signups.clear()


class _Caller(NamedTuple):
    id: str
    is_admin: bool


def _caller(
    authorization: str | None = Header(default=None),
    x_mock_role: str | None = Header(default=None),
    x_mock_user_id: str = Header(default="mock-user-1"),
) -> _Caller:
    scheme, _, token = (authorization or "").partition(" ")
    if not x_mock_role and not (scheme.lower() == "bearer" and token.strip()):
        raise HTTPException(status_code=401, detail="Not authenticated")
    return _Caller(x_mock_user_id, (x_mock_role or "").lower() == "admin")


def _circle_role(circle_id: str, user_id: str) -> str | None:
    members = mock_admin._stores()._memberships.get(circle_id, [])
    return next((m.role.value for m in members if m.user_id == user_id), None)


def _sees(sheet: SevaSheet, caller: _Caller) -> bool:
    return (
        sheet.circle_id is None
        or caller.is_admin
        or _circle_role(sheet.circle_id, caller.id) is not None
    )


def _coordinates(circle_id: str | None, caller: _Caller) -> bool:
    if caller.is_admin:
        return True
    return circle_id is not None and _circle_role(circle_id, caller.id) in ("admin", "moderator")


def _require_coordinator(circle_id: str | None, caller: _Caller) -> None:
    if not _coordinates(circle_id, caller):
        raise HTTPException(status_code=403, detail="Insufficient role")


def _sheet(sheet_id: str, caller: _Caller) -> SevaSheet:
    sheet = _sheets.get(sheet_id)
    if sheet is None or not _sees(sheet, caller):
        raise HTTPException(status_code=404, detail="Sheet not found")
    return sheet


def _shift(shift_id: str, caller: _Caller) -> tuple[SevaShift, SevaSheet]:
    shift = _shifts.get(shift_id)
    if shift is None or not _sees(_sheets[shift.sheet_id], caller):
        raise HTTPException(status_code=404, detail="Shift not found")
    return shift, _sheets[shift.sheet_id]


@router.post("/sheets", response_model=SevaSheetSaved, status_code=201)
def add_sheet(body: SevaSheetCreate, caller: _Caller = Depends(_caller)) -> SevaSheetSaved:
    if body.circle_id is not None and body.circle_id not in mock_admin._stores()._circles:
        raise HTTPException(status_code=404, detail="Circle not found")
    _require_coordinator(body.circle_id, caller)
    now = datetime.now(timezone.utc)
    sheet = SevaSheet(
        id=str(uuid.uuid4()),
        titles=body.titles,
        circle_id=body.circle_id,
        created_by=caller.id,
        created_at=now,
        updated_at=now,
    )
    _sheets[sheet.id] = sheet
    return SevaSheetSaved(sheet=sheet)


@router.get("/sheets", response_model=SevaSheetList)
def list_sheets(caller: _Caller = Depends(_caller)) -> SevaSheetList:
    return SevaSheetList(
        items=[s for s in reversed(_sheets.values()) if _coordinates(s.circle_id, caller)]
    )


@router.patch("/sheets/{sheet_id}", response_model=SevaSheetSaved)
def patch_sheet(
    sheet_id: str, body: SevaSheetPatch, caller: _Caller = Depends(_caller)
) -> SevaSheetSaved:
    sheet = _sheet(sheet_id, caller)
    _require_coordinator(sheet.circle_id, caller)
    if body.titles is not None:
        sheet = sheet.model_copy(
            update={"titles": body.titles, "updated_at": datetime.now(timezone.utc)}
        )
        _sheets[sheet_id] = sheet
    return SevaSheetSaved(sheet=sheet)


@router.post("/sheets/{sheet_id}/cancel", response_model=SevaSheetSaved)
def cancel_sheet(
    sheet_id: str, body: SevaCancel | None = None, caller: _Caller = Depends(_caller)
) -> SevaSheetSaved:
    sheet = _sheet(sheet_id, caller)
    _require_coordinator(sheet.circle_id, caller)
    if not sheet.cancelled:
        sheet = sheet.model_copy(
            update={"cancelled": True, "updated_at": datetime.now(timezone.utc)}
        )
        _sheets[sheet_id] = sheet
    return SevaSheetSaved(sheet=sheet)


@router.post("/shifts/{shift_id}/cancel", response_model=SevaShiftSaved)
def cancel_shift(
    shift_id: str, body: SevaCancel | None = None, caller: _Caller = Depends(_caller)
) -> SevaShiftSaved:
    shift, sheet = _shift(shift_id, caller)
    _require_coordinator(sheet.circle_id, caller)
    _shifts[shift_id] = shift.model_copy(update={"cancelled": True})
    return SevaShiftSaved(shift=_shifts[shift_id])


@router.post("/sheets/{sheet_id}/shifts", response_model=SevaShiftSaved, status_code=201)
def add_shift(
    sheet_id: str, body: SevaShiftCreate, caller: _Caller = Depends(_caller)
) -> SevaShiftSaved:
    _require_coordinator(_sheet(sheet_id, caller).circle_id, caller)
    shift = SevaShift(
        **body.model_dump(exclude={"contract_version"}), id=str(uuid.uuid4()), sheet_id=sheet_id
    )
    _shifts[shift.id] = shift
    return SevaShiftSaved(shift=shift)


@router.get("/sheets/{sheet_id}/shifts", response_model=SevaShiftList)
def list_shifts(sheet_id: str, caller: _Caller = Depends(_caller)) -> SevaShiftList:
    _require_coordinator(_sheet(sheet_id, caller).circle_id, caller)
    mine = [s for s in _shifts.values() if s.sheet_id == sheet_id]
    return SevaShiftList(items=sorted(mine, key=lambda s: s.starts_at))


@router.patch("/shifts/{shift_id}", response_model=SevaShiftSaved)
def patch_shift(
    shift_id: str, body: SevaShiftPatch, caller: _Caller = Depends(_caller)
) -> SevaShiftSaved:
    shift, sheet = _shift(shift_id, caller)
    _require_coordinator(sheet.circle_id, caller)
    changes = body.model_dump(exclude={"contract_version"}, exclude_none=True)
    try:
        changed = SevaShift.model_validate({**shift.model_dump(), **changes})
    except ValidationError:
        raise HTTPException(status_code=422, detail="ends_at must be after starts_at") from None
    if changed.capacity < len(_signups.get(shift_id, {})):
        raise HTTPException(status_code=409, detail="More people than that have signed up")
    _shifts[shift_id] = changed
    return SevaShiftSaved(shift=changed)


@router.get("/shifts/{shift_id}/signups", response_model=SevaAttendeeList)
def list_signups(shift_id: str, caller: _Caller = Depends(_caller)) -> SevaAttendeeList:
    _, sheet = _shift(shift_id, caller)
    _require_coordinator(sheet.circle_id, caller)
    items = []
    for signup in _signups.get(shift_id, {}).values():
        user = mock_admin._users.get(signup.user_id)
        name = user.name if user is not None else "Unknown"
        items.append(SevaAttendee(**signup.model_dump(), name=name))
    return SevaAttendeeList(items=items)


@router.get("/shifts", response_model=SevaElderList)
def list_upcoming(caller: _Caller = Depends(_caller)) -> SevaElderList:
    now = datetime.now(timezone.utc)
    items = []
    for shift in sorted(_shifts.values(), key=lambda s: s.starts_at):
        sheet = _sheets[shift.sheet_id]
        if shift.cancelled or sheet.cancelled:
            continue
        if shift.starts_at <= now or not _sees(sheet, caller):
            continue
        signups = _signups.get(shift.id, {})
        items.append(
            SevaElderShift(
                **shift.model_dump(include={"id", "sheet_id", "starts_at", "ends_at", "place"}),
                titles=sheet.titles,
                places_left=max(0, shift.capacity - len(signups)),
                signed_up=caller.id in signups,
            )
        )
    return SevaElderList(items=items)


@router.post("/shifts/{shift_id}/signup", response_model=SevaSignupSaved)
def sign_up(
    shift_id: str, body: SevaSignupCreate | None = None, caller: _Caller = Depends(_caller)
) -> SevaSignupSaved:
    shift, sheet = _shift(shift_id, caller)
    user_id = body.user_id if body is not None else None
    if user_id is not None:
        _require_coordinator(sheet.circle_id, caller)
    user_id = user_id or caller.id
    signups = _signups.setdefault(shift_id, {})
    signup = signups.get(user_id)
    if signup is None:
        if shift.cancelled or sheet.cancelled:
            raise HTTPException(status_code=409, detail="The shift is cancelled")
        if shift.starts_at <= datetime.now(timezone.utc):
            raise HTTPException(status_code=409, detail="The shift has started")
        if len(signups) >= shift.capacity:
            raise HTTPException(status_code=409, detail="The shift is full")
        signup = SevaSignup(
            shift_id=shift_id, user_id=user_id, signed_up_at=datetime.now(timezone.utc)
        )
        signups[user_id] = signup
    return SevaSignupSaved(signup=signup)


@router.delete("/shifts/{shift_id}/signup", status_code=204)
def cancel_own_signup(shift_id: str, caller: _Caller = Depends(_caller)) -> Response:
    _shift(shift_id, caller)
    _signups.get(shift_id, {}).pop(caller.id, None)
    return Response(status_code=204)


@router.delete("/shifts/{shift_id}/signups/{user_id}", status_code=204)
def cancel_signup(shift_id: str, user_id: str, caller: _Caller = Depends(_caller)) -> Response:
    _, sheet = _shift(shift_id, caller)
    if user_id != caller.id:
        _require_coordinator(sheet.circle_id, caller)
    _signups.get(shift_id, {}).pop(user_id, None)
    return Response(status_code=204)

"""`POST /onboarding/family` and its photo and claim routes in the mock chat gateway.

Same rules and status codes as contracts/chat/family.py says the real gateway has: only a moderator
or an admin may set an elder up; the elder is always an `elder` and joins only circles the caller is
in, as a plain member; the same `client_request_id` from the same person is the same elder; a
renewal replaces the code and never extends it; once the elder has signed in, or the code has
expired, nobody can mint a new one. The claim itself is issued through mock/claims.py, so
`POST /onboarding/claim` works end to end.

The mock's `qr_png` is a fixed placeholder image: it does not encode the code. In memory, resets on
restart."""

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response

from contracts.chat.admin_org import AdminUserOut, SiteRole
from contracts.chat.circles import CircleKind, Membership
from contracts.chat.family import FamilySetupIn, FamilySetupOut
from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.mock import app as mock_app
from contracts.chat.mock import claims as mock_claims
from contracts.chat.mock import people as mock_people
from contracts.chat.people import PhotoOut

router = APIRouter(tags=["onboarding"])

SETUPS_PER_DAY = 5
ASK_AN_ADMIN = "The elder has already signed in, or the code has expired: ask an admin."

# A valid 1x1 PNG. The real gateway draws the claim URL into a QR; the mock does not.
_PLACEHOLDER_QR = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4"
    "2mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class _Setup:
    elder_id: str
    set_up_by: str
    client_request_id: str
    photo_consent: bool
    name: str
    circle_ids: list[str]
    created_at: datetime
    code: str = ""  # the code this setup last made; an admin's re-issue voids it


_setups: dict[str, _Setup] = {}  # elder id -> the setup
_by_request: dict[tuple[str, str], str] = {}  # (caller, client_request_id) -> elder id


def reset() -> None:
    _setups.clear()
    _by_request.clear()


def pairs() -> list[tuple[str, str]]:
    """(family member, elder) for every setup: they see each other with no circle in common."""
    return [(s.set_up_by, s.elder_id) for s in _setups.values()]


def _may_set_up(
    x_mock_role: str | None = Header(default=None),
    x_mock_user_id: str = Header(default="mock-user-1"),
) -> str:
    if (x_mock_role or "").lower() not in ("moderator", "admin"):
        raise HTTPException(
            status_code=403, detail="Only a moderator or an admin may set someone up"
        )
    return x_mock_user_id


def _caller(x_mock_user_id: str = Header(default="mock-user-1")) -> str:
    return x_mock_user_id


def _setup_of(elder_id: str, caller: str) -> _Setup:
    setup = _setups.get(elder_id)
    if setup is None or setup.set_up_by != caller:
        raise HTTPException(status_code=404, detail="No such setup")
    return setup


def _out(setup: _Setup, code: str, expires_at: datetime) -> FamilySetupOut:
    return FamilySetupOut(
        user_id=setup.elder_id,
        name=setup.name,
        claim_code=code,
        expires_at=expires_at,
        qr_png=_PLACEHOLDER_QR,
        circle_ids_joined=list(setup.circle_ids),
    )


def _own_claim(setup: _Setup) -> mock_claims._Claim | None:
    """The claim this setup made, while it is unused and no admin's code has replaced it."""
    claim = mock_claims._claims.get(setup.code)
    if claim is None or claim.used or claim.voided:
        return None
    return claim


def _renew(setup: _Setup) -> tuple[str, datetime]:
    """Replace the setup's own code, only while it is unused and unexpired, and keep its expiry."""
    claim = _own_claim(setup)
    if claim is None or claim.expires_at <= _now():
        raise HTTPException(status_code=409, detail=ASK_AN_ADMIN)
    claim.voided = True
    setup.code = secrets.token_urlsafe(32)
    mock_claims._claims[setup.code] = mock_claims._Claim(
        user_id=setup.elder_id, expires_at=claim.expires_at
    )
    return setup.code, claim.expires_at


@router.post("/onboarding/family", response_model=FamilySetupOut, status_code=201)
def set_an_elder_up(
    body: FamilySetupIn, response: Response, caller: str = Depends(_may_set_up)
) -> FamilySetupOut:
    # The circles first: one that does not exist and one the caller is not in are the same 403
    # (the route must not reveal which circles exist); nothing is made until every check passes.
    for circle_id in body.circle_ids:
        if circle_id not in mock_app._circles:
            raise HTTPException(status_code=403, detail="Not a member of this circle")
    for circle_id in body.circle_ids:
        if not any(m.user_id == caller for m in mock_app._memberships.get(circle_id, [])):
            raise HTTPException(status_code=403, detail="Not a member of this circle")
    if not any(mock_app._circles[c].kind is CircleKind.GROUP for c in body.circle_ids):
        raise HTTPException(
            status_code=422,
            detail="At least one circle must be a group circle: the elder would see nobody",
        )

    request_id = str(body.client_request_id)
    known = _by_request.get((caller, request_id))
    if known is not None:  # a retry: the same elder, a fresh code, the same expiry (or a 409)
        setup = _setups[known]
        code, expires_at = _renew(setup)
        response.status_code = 200
        return _out(setup, code, expires_at)

    now = _now()
    today = [
        s
        for s in _setups.values()
        if s.set_up_by == caller and s.created_at > now - timedelta(days=1)
    ]
    if len(today) >= SETUPS_PER_DAY:
        raise HTTPException(
            status_code=429, detail="That is as many people as you can set up in a day"
        )

    elder = AdminUserOut(
        id=str(uuid.uuid4()),
        name=body.name,
        preferred_language=body.preferred_language,
        role=SiteRole.ELDER,
        created_at=now,
    )
    mock_admin._users[elder.id] = elder
    for circle_id in body.circle_ids:
        mock_app._memberships.setdefault(circle_id, []).append(
            Membership(circle_id=circle_id, user_id=elder.id, role="member", joined_at=now)
        )
    setup = _Setup(
        elder_id=elder.id,
        set_up_by=caller,
        client_request_id=request_id,
        photo_consent=body.photo_consent,
        name=body.name,
        circle_ids=list(body.circle_ids),
        created_at=now,
    )
    _setups[elder.id] = setup
    _by_request[(caller, request_id)] = elder.id
    setup.code, expires_at = mock_claims.issue(elder.id)
    return _out(setup, setup.code, expires_at)


@router.put("/onboarding/family/{elder_id}/photo", response_model=PhotoOut)
async def add_the_elders_photo(
    elder_id: str,
    request: Request,
    caller: str = Depends(_caller),
    x_mock_role: str | None = Header(default=None),
) -> PhotoOut:
    setup = _setup_of(elder_id, caller)
    _may_set_up(x_mock_role, caller)  # still a moderator or admin today
    if not setup.photo_consent:
        raise HTTPException(status_code=409, detail="No photo consent was given for this person")
    if _own_claim(setup) is None:
        raise HTTPException(
            status_code=409,
            detail="They have signed in, or have a new code from an admin: "
            "the photo is theirs now.",
        )
    return mock_people.set_photo(elder_id, await request.body())


@router.post("/onboarding/family/{elder_id}/claim", response_model=FamilySetupOut)
def a_fresh_qr(
    elder_id: str,
    caller: str = Depends(_caller),
    x_mock_role: str | None = Header(default=None),
) -> FamilySetupOut:
    setup = _setup_of(elder_id, caller)  # 404 before anything about the caller's role
    _may_set_up(x_mock_role, caller)  # still a moderator or admin today
    code, expires_at = _renew(setup)
    return _out(setup, code, expires_at)

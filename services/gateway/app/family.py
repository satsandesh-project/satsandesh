"""Setting an elder up from a family member's phone, and faces before names (Week 13).

    POST   /onboarding/family                  moderator or admin    -> FamilySetupOut (201, or 200 on a retry)
    PUT    /onboarding/family/{id}/photo       who set them up       -> PhotoOut
    POST   /onboarding/family/{id}/claim       who set them up       -> FamilySetupOut (a fresh QR)
    PUT    /me/photo, DELETE /me/photo         me                    -> PhotoOut / 204
    GET    /people                             me                    -> PeopleList
    GET    /people/photo/{id}?key=             the key IS the permission -> image/jpeg

The contract is contracts/chat/family.py and people.py, the decisions are OPEN_QUESTIONS 55-61, the
store is app/db/family.py and the photos are app/photos.py. This file is only the HTTP face of them.

**A second way to create a member.** Until now a member was made by an admin (`POST /admin/users`) or by
an invite (`POST /onboarding/invite`). This is a third, so its limits matter and are all enforced here:
the caller's USER role must be `moderator` or `admin`; the new account is always an `elder`; it joins
only circles the caller is in, as a plain `member`, and at least one must be a `group` circle; at most
`FAMILY_SETUPS_PER_DAY` (5) a day per person; and the elder gets no session token, only the single-use
claim of app/db/claims.py, which this module never edits.

**The link in the QR is never built from an unchecked header.** `<origin>/claim#claim=<code>` uses the
request's own `Origin`, and only if it is one of `CORS_ORIGINS`; otherwise 422.

**The code is a credential.** It is in the response body only, never in a log line, a header or a URL,
and every response that carries one is `Cache-Control: no-store`.
"""

from __future__ import annotations

import base64
import io
import uuid

import qrcode
from contracts.chat.family import FamilySetupIn, FamilySetupOut
from contracts.chat.people import PeopleList, Person, PhotoOut
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from app import photos
from app.auth import get_current_user
from app.config import get_settings
from app.db.base import get_db
from app.db.family import (
    ClaimUnavailable,
    DailyLimitReached,
    FamilySetup,
    NoGroupCircle,
    NotYourCircle,
    create_setup,
    holds_setup_claim,
    renew_claim,
)
from app.db.models import Circle, Membership
from app.db.models import User as DbUser
from app.media import read_body_capped
from app.models import User
from app.users import _supported_languages

router = APIRouter(tags=["family"])

# What app/auth.py's legacy sign-in calls a person it has never heard of. Someone still called this has
# not told us who they are, so they are never listed, and their own row may be given a real name.
PLACEHOLDER_NAME = "Test Elder"
_SETTERS = ("moderator", "admin")
_NOT_FOUND = "Not found"


def _uuid(value: str | uuid.UUID) -> uuid.UUID | None:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (ValueError, AttributeError):
        return None


def _claim_origin(request: Request) -> str:
    """The request's Origin, if it is one the gateway trusts to build a sign-in link for."""
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    allowed = {o.strip().rstrip("/") for o in get_settings().CORS_ORIGINS}
    if not origin or origin not in allowed:
        raise HTTPException(
            status_code=422,
            detail="This page's address is not one the gateway builds sign-in links for.",
        )
    return origin


def _qr_data_url(link: str) -> str:
    out = io.BytesIO()
    qrcode.make(link).save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def _setup_out(
    db: Session,
    elder_id: uuid.UUID,
    circle_ids: list[uuid.UUID],
    code: str,
    expires_at,
    origin: str,
) -> FamilySetupOut:
    elder = db.get(DbUser, elder_id)
    return FamilySetupOut(
        user_id=str(elder_id),
        name=elder.name,
        claim_code=code,
        expires_at=expires_at,
        qr_png=_qr_data_url(f"{origin}/claim#claim={code}"),
        circle_ids_joined=[str(c) for c in circle_ids],
    )


def _require_setter(db: Session, setter_id: uuid.UUID | None) -> None:
    """403 unless this person is a moderator or an admin NOW: asked every time a code is made."""
    # The role is the DATABASE's (`users.role`, which only an admin sets), not the caller's wire role:
    # in legacy sign-in mode (the elder app's own, where a person's id is their token) app/auth.py
    # builds every caller as an "elder" whatever their row says, so the wire role would refuse every
    # moderator who uses the elder app. NOTE the limit: in that mode this check is exactly as strong as
    # the secrecy of the moderator's id (see OPEN_QUESTIONS 57); in `jwt` mode it is a real check.
    row = db.get(DbUser, setter_id) if setter_id is not None else None
    if row is None or row.role not in _SETTERS:
        raise HTTPException(
            status_code=403, detail="Only a moderator or an admin may set someone up."
        )


@router.post("/onboarding/family", response_model=FamilySetupOut, status_code=201)
def set_an_elder_up(
    body: FamilySetupIn,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FamilySetupOut:
    setter_id = _uuid(user.id)
    _require_setter(db, setter_id)
    origin = _claim_origin(request)
    if body.preferred_language not in _supported_languages():
        raise HTTPException(
            status_code=422,
            detail=(
                f"preferred_language {body.preferred_language!r} is not one the pipeline "
                f"can render ({sorted(_supported_languages())})"
            ),
        )
    circle_ids = [_uuid(c) for c in body.circle_ids]
    if any(c is None for c in circle_ids):
        # A string that is not even an id is not one of mine either: the same 403.
        raise HTTPException(status_code=403, detail="Every circle must be one of yours.")

    try:
        result = create_setup(
            db,
            set_up_by=setter_id,
            client_request_id=body.client_request_id,
            name=body.name,
            preferred_language=body.preferred_language,
            circle_ids=circle_ids,
            photo_consent=body.photo_consent,
            daily_limit=get_settings().FAMILY_SETUPS_PER_DAY,
        )
        if body.my_name:
            me = db.get(DbUser, setter_id)
            if me is not None and me.name == PLACEHOLDER_NAME:  # never a real name
                me.name = body.my_name
        out = _setup_out(
            db, result.elder_id, result.circle_ids, result.code, result.expires_at, origin
        )
        db.commit()
    except NotYourCircle:
        db.rollback()
        raise HTTPException(status_code=403, detail="Every circle must be one of yours.") from None
    except NoGroupCircle:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail="Choose at least one group circle, or they would see nobody.",
        ) from None
    except DailyLimitReached:
        db.rollback()
        raise HTTPException(
            status_code=429, detail="That is as many people as you can set up in a day."
        ) from None
    except ClaimUnavailable as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except BaseException:
        db.rollback()
        raise

    response.headers["Cache-Control"] = "no-store"
    response.status_code = 201 if result.created else 200
    return out


def _own_setup(db: Session, elder_id: str, user: User) -> FamilySetup:
    """The family_setups row, if THIS person made it; 404 for anyone else and for an unknown id (the
    route does not say which ids exist)."""
    elder, me = _uuid(elder_id), _uuid(user.id)
    setup = db.get(FamilySetup, elder) if elder is not None else None
    if setup is None or me is None or setup.set_up_by != me:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return setup


@router.post("/onboarding/family/{elder_id}/claim", response_model=FamilySetupOut)
def a_fresh_qr(
    elder_id: str,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FamilySetupOut:
    setup = _own_setup(db, elder_id, user)
    _require_setter(db, setup.set_up_by)
    origin = _claim_origin(request)
    try:
        code, expires_at = renew_claim(db, setup.elder_id)
        circle_ids = list(
            db.scalars(
                select(Membership.circle_id)
                .where(Membership.user_id == setup.elder_id)
                .order_by(Membership.joined_at, Membership.circle_id)
            )
        )
        out = _setup_out(db, setup.elder_id, circle_ids, code, expires_at, origin)
        db.commit()
    except ClaimUnavailable as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None
    response.headers["Cache-Control"] = "no-store"
    return out


def _photo_out(photo_id: str) -> PhotoOut:
    url, expires_at = photos.photo_url(photo_id)
    return PhotoOut(photo_url=url, expires_at=expires_at)


@router.put("/onboarding/family/{elder_id}/photo", response_model=PhotoOut)
async def add_the_elders_photo(
    elder_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PhotoOut:
    setup = _own_setup(db, elder_id, user)
    _require_setter(db, setup.set_up_by)
    if setup.photo_consent_at is None:
        raise HTTPException(status_code=409, detail="No photo was agreed to for this person.")
    if not holds_setup_claim(db, setup.elder_id):  # used, or replaced by an admin's
        raise HTTPException(
            status_code=409,
            detail="They have signed in, or have a new code from an admin: the photo is theirs now.",
        )
    data = await read_body_capped(request, get_settings().PHOTO_MAX_UPLOAD_BYTES)
    # decoding and resizing are slow: in a worker thread, not on the loop every request shares
    try:
        stored = await run_in_threadpool(photos.store_photo, db, setup.elder_id, data)
    except LookupError:  # their account was erased meanwhile
        raise HTTPException(status_code=404, detail=_NOT_FOUND) from None
    return _photo_out(stored)


@router.get("/me/photo", response_model=PhotoOut)
def get_my_photo(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> PhotoOut:
    """My own photo's current link (a fresh signed one each time), or 404 if I have none. The elder
    app's /my-photo page needs it: /people never lists the caller."""
    me = _uuid(user.id)
    row = db.get(DbUser, me) if me is not None else None
    if row is None or not row.photo:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return _photo_out(row.photo)


@router.put("/me/photo", response_model=PhotoOut)
async def put_my_photo(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PhotoOut:
    me = _uuid(user.id)
    if me is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    data = await read_body_capped(request, get_settings().PHOTO_MAX_UPLOAD_BYTES)
    try:
        return _photo_out(await run_in_threadpool(photos.store_photo, db, me, data))
    except LookupError:
        raise HTTPException(status_code=404, detail=_NOT_FOUND) from None


@router.delete("/me/photo", status_code=204)
def delete_my_photo(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Response:
    me = _uuid(user.id)
    if me is not None:
        photos.remove_photo(db, me)
    return Response(status_code=204)


@router.get("/people", response_model=PeopleList)
def list_people(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> PeopleList:
    """People who share a GROUP circle with me, plus the other person in my family setup. One query,
    however many people there are. Not me, no duplicates, sorted by name, never "Test Elder"."""
    me = _uuid(user.id)
    if me is None:
        return PeopleList(items=[])
    mine = aliased(Membership)
    my_group_circles = (
        select(mine.circle_id)
        .join(Circle, Circle.id == mine.circle_id)
        .where(mine.user_id == me, Circle.kind == "group")
    )
    shares_a_circle = select(Membership.user_id).where(Membership.circle_id.in_(my_group_circles))
    ones_i_set_up = select(FamilySetup.elder_id).where(FamilySetup.set_up_by == me)
    who_set_me_up = select(FamilySetup.set_up_by).where(FamilySetup.elder_id == me)
    rows = db.execute(
        select(DbUser.id, DbUser.name, DbUser.photo)
        .where(
            DbUser.id != me,
            DbUser.name != PLACEHOLDER_NAME,
            or_(
                DbUser.id.in_(shares_a_circle),
                DbUser.id.in_(ones_i_set_up),
                DbUser.id.in_(who_set_me_up),
            ),
        )
        .order_by(func.lower(DbUser.name), DbUser.id)
    ).all()
    return PeopleList(
        items=[
            Person(
                id=str(row.id),
                name=row.name,
                photo_url=photos.photo_url(row.photo)[0] if row.photo else None,
            )
            for row in rows
        ]
    )


@router.get("/people/photo/{photo_id}")
def get_photo(photo_id: str, key: str = "") -> Response:
    """No sign-in: the signed key is the permission. A bad, missing, expired or unknown key, and a photo
    that was replaced or removed, all answer the SAME 404."""
    data = photos.read_photo(photo_id) if photos.verify_key(photo_id, key) else None
    if data is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={
            # private: it is a person's face, not for a shared cache. An hour, not a day: a removed photo
            # should not keep showing on a phone that has it for long.
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )

"""
Circle invites in the mock chat gateway: same rules as contracts/chat/invites.py
describes, so the console and the app can be built before the real routes exist.

No audit rows yet: the new `AdminActionKind` values come with the gateway's
migration. In-memory, resets on restart.
"""

import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Response

from contracts.chat.circles import Membership
from contracts.chat.invites import (
    CircleInviteCreate,
    CircleInviteCreated,
    CircleInviteList,
    CircleInviteOut,
    CircleInviteRedeemIn,
)
from contracts.chat.mock import admin_org as mock_admin

router = APIRouter(tags=["invites"])

GONE = "This invite has already been used, has expired, or is not valid."

_by_code: dict[str, CircleInviteOut] = {}


def reset() -> None:
    _by_code.clear()


@router.post(
    "/admin/circles/{circle_id}/invites", response_model=CircleInviteCreated, status_code=201
)
def issue_invite(
    circle_id: str,
    body: CircleInviteCreate,
    admin_id: str = Depends(mock_admin._require_admin),
) -> CircleInviteCreated:
    mock_admin._circle(circle_id)
    now = datetime.now(timezone.utc)
    invite = CircleInviteOut(
        id=str(uuid.uuid4()),
        circle_id=circle_id,
        created_by=admin_id,
        created_at=now,
        expires_at=now + timedelta(days=body.expires_in_days),
        max_uses=body.max_uses,
        uses=0,
    )
    code = secrets.token_urlsafe(32)
    _by_code[code] = invite
    return CircleInviteCreated(invite=invite, invite_code=code)


@router.get("/admin/circles/{circle_id}/invites", response_model=CircleInviteList)
def list_invites(
    circle_id: str, _admin: str = Depends(mock_admin._require_admin)
) -> CircleInviteList:
    mock_admin._circle(circle_id)
    items = [i for i in _by_code.values() if i.circle_id == circle_id]
    return CircleInviteList(items=list(reversed(items)))


@router.delete("/admin/circles/{circle_id}/invites/{invite_id}", status_code=204)
def revoke_invite(
    circle_id: str, invite_id: str, _admin: str = Depends(mock_admin._require_admin)
) -> Response:
    for invite in _by_code.values():
        if invite.id == invite_id and invite.circle_id == circle_id:
            # Revoking twice is not an error, and keeps the first time.
            invite.revoked_at = invite.revoked_at or datetime.now(timezone.utc)
            return Response(status_code=204)
    raise HTTPException(status_code=404, detail="Invite not found")


@router.post("/circles/invites/redeem", response_model=Membership)
def redeem_invite(
    body: CircleInviteRedeemIn, x_mock_user_id: str = Header(default="mock-user-1")
) -> Membership:
    invite = _by_code.get(body.invite_code)
    now = datetime.now(timezone.utc)
    if invite is None or invite.revoked_at is not None or invite.expires_at <= now:
        raise HTTPException(status_code=410, detail=GONE)
    members = mock_admin._stores()._memberships.setdefault(invite.circle_id, [])
    for membership in members:
        if membership.user_id == x_mock_user_id:
            return membership
    if invite.uses >= invite.max_uses:
        raise HTTPException(status_code=410, detail=GONE)
    invite.uses += 1
    membership = Membership(
        circle_id=invite.circle_id, user_id=x_mock_user_id, role="member", joined_at=now
    )
    members.append(membership)
    return membership

"""
Circle invites (issue #198): an expiring, revocable code in place of the circle ID.

A site admin issues a code for one circle and hands it out as a QR or a link
(`<app>/#join=<code>`). A signed-in person redeems it and becomes a `member`.

- The code is returned ONCE, when issued. It is never listed, and the gateway
  stores only its hash.
- A code works `max_uses` times (default 1) until `expires_at`, unless revoked.
  Several codes for one circle can be live; issuing one does not void another.
- An unknown, used up, expired or revoked code all answer the same **410**.
- Redeeming when already a member returns the existing membership, unchanged,
  and does not spend a use.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from contracts.chat.common import VersionedModel

# Same shape as a sign-in claim code (contracts/chat/claims.py).
INVITE_CODE_PATTERN = r"^[A-Za-z0-9_-]{16,128}$"

DEFAULT_EXPIRY_DAYS = 7
MAX_EXPIRY_DAYS = 30
MAX_INVITE_USES = 100


class CircleInviteCreate(VersionedModel):
    """Request body for `POST /admin/circles/{id}/invites`."""

    expires_in_days: int = Field(default=DEFAULT_EXPIRY_DAYS, ge=1, le=MAX_EXPIRY_DAYS)
    max_uses: int = Field(default=1, ge=1, le=MAX_INVITE_USES)


class CircleInviteOut(BaseModel):
    """One invite, as listed. No code. Nested, so no contract_version of its own."""

    id: str
    circle_id: str
    created_by: str
    created_at: datetime
    expires_at: datetime
    max_uses: int
    uses: int
    revoked_at: datetime | None = None


class CircleInviteCreated(VersionedModel):
    """Response for issuing: the only time the code is shown."""

    invite: CircleInviteOut
    invite_code: str = Field(pattern=INVITE_CODE_PATTERN)


class CircleInviteList(VersionedModel):
    """Response for `GET /admin/circles/{id}/invites`, newest first."""

    items: list[CircleInviteOut]


class CircleInviteRedeemIn(VersionedModel):
    """Request body for `POST /circles/invites/redeem` (signed in). The response
    is a `Membership` (contracts/chat/circles.py)."""

    invite_code: str = Field(pattern=INVITE_CODE_PATTERN)

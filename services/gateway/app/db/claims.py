"""The `member_claims` table: single-use sign-in codes (contracts/chat/claims.py).

An admin issues a code for a person (`POST /admin/users/{id}/claim`, app/admin_org.py); the
person's device trades it ONCE for a signed session token (`POST /onboarding/claim`,
app/onboarding.py). The code is the authority on that second route -- it carries no other
authentication -- so the rules below are what keep it safe:

- **Only a hash is kept.** `code_hash` is the SHA-256 of the code. The code is 32 random bytes
  (`secrets.token_urlsafe(32)`), so it cannot be guessed and a plain, unsalted hash is enough;
  someone who reads the table cannot sign in with what they read.
- **One live code per person.** `user_id` is the primary key, and issuing is one
  `INSERT ... ON CONFLICT (user_id) DO UPDATE`: a new code replaces the earlier one in the same
  statement, so two admins issuing at the same moment still leave exactly one live code.
- **A code works once.** Redeeming is one `DELETE ... RETURNING` (the pattern `invites` uses,
  app/onboarding.py's `activate_invite`): the first redemption takes the row's lock and deletes
  it, and a second one racing it waits on that lock and then finds nothing. A redemption racing
  a re-issue for the same person loses too: Postgres re-checks the row after the lock, and the
  hash has changed.
- **Unknown, used, replaced and expired codes look the same** to the caller (one 410, `GONE`),
  so the route cannot be used to learn which codes exist.

Not here, on purpose: revoking a code without issuing a new one, and revoking the session token
a code has already been traded for (app/tokens.py has no revocation). Expired rows are cleared
whenever any code is issued, not by a sweeper: a row is a hash and a date, and it can never be
redeemed once expired.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.base import Base

# Same as the mock (contracts/chat/mock/claims.py) and the contract's AdminClaimOut docstring.
CLAIM_TTL = timedelta(days=7)
# The same words for every refused code; the mock uses them too.
GONE = "This code has already been used, has expired, or is not valid."


class MemberClaim(Base):
    __tablename__ = "member_claims"

    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        # CASCADE: a code is meaningless without its person; removing them must not leave a code
        # that would sign in as nobody.
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    code_hash: Mapped[str] = mapped_column(sa.Text, nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)


def hash_code(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def issue_claim(
    session: Session, user_id: uuid.UUID, *, now: datetime | None = None
) -> tuple[str, datetime]:
    """A fresh code for `user_id`, replacing any earlier one. The caller commits (with the audit
    row, in the same transaction). The returned code exists nowhere else: hand it to the admin
    and forget it."""
    now = now or datetime.now(UTC)
    code = secrets.token_urlsafe(32)
    expires_at = now + CLAIM_TTL
    session.execute(
        delete(MemberClaim).where(MemberClaim.expires_at <= now, MemberClaim.user_id != user_id)
    )
    stmt = insert(MemberClaim).values(
        user_id=user_id, code_hash=hash_code(code), expires_at=expires_at, created_at=now
    )
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=[MemberClaim.user_id],
            set_={
                "code_hash": stmt.excluded.code_hash,
                "expires_at": stmt.excluded.expires_at,
                "created_at": stmt.excluded.created_at,
            },
        )
    )
    return code, expires_at


def redeem_claim(session: Session, code: str, *, now: datetime | None = None) -> uuid.UUID | None:
    """The person the code was issued for, consuming it; None if it is unknown, used, replaced or
    expired (the caller answers all four the same way). The caller commits."""
    now = now or datetime.now(UTC)
    return session.execute(
        delete(MemberClaim)
        .where(MemberClaim.code_hash == hash_code(code), MemberClaim.expires_at > now)
        .returning(MemberClaim.user_id)
    ).scalar_one_or_none()

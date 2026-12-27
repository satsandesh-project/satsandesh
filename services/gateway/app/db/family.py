"""Setting an elder up from a family member's phone: the `family_setups` table and what writes it
(contracts/chat/family.py; OPEN_QUESTIONS 55-61). No routes here: app/family.py (a later PR) is the
HTTP face of `create_setup`, `renew_claim` and `setups_since`.

**One transaction.** `create_setup` writes the elder (a `users` row, role always `elder`), their
memberships (plain `member`, only in circles the setter is in), the `family_setups` row and the elder's
sign-in claim, and COMMITS NOTHING: the caller's transaction is the unit. The writes also sit in a
savepoint, so a failure half way takes back its own work even before the caller rolls back.

**A retry is the same elder.** `(set_up_by, client_request_id)` is unique. A repeat finds the row and
renews the claim instead of making anyone. Two requests racing each other both pass the first look and
meet at the unique index: the loser's savepoint is rolled back (taking its half-made elder with it) and
it falls through to the same renewal. The code is stored only as a hash, so a retry cannot be shown the
old code: it gets a NEW one, with the SAME expiry (a retry never gives more time).

**Renewing.** `renew_claim` replaces the code ONLY while the claim THIS SETUP made is unused and
unexpired, as a single `UPDATE ... RETURNING expires_at` on `member_claims`. An admin's re-issue (the
elder's new phone) is not the family's to replace: the setup's own claim carries the setup's
`created_at`, renewing keeps it, and `issue_claim` changes it. It does not use `issue_claim`, which is
an INSERT ... ON CONFLICT and would bring back a claim for someone who has already used theirs.
Redeeming is a `DELETE ... RETURNING` on the same row, so the two serialise on the row lock: a renewal
that waits on a redemption finds nothing (`ClaimUnavailable`), and a redemption that waits on a renewal
finds a different hash and loses. Either way nobody ends up with a way in that the other did not allow.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.base import Base
from app.db.claims import MemberClaim, hash_code, issue_claim
from app.db.models import Circle, Membership, User

ASK_AN_ADMIN = "The elder has already signed in, or the code has expired: ask an admin."
_DUPLICATE_REQUEST = "uq_family_setups_set_up_by_client_request_id"


class FamilySetup(Base):
    """One row per elder set up this way: who did it, under which request id, and whether a photo
    was agreed to. The elder is the primary key, so an elder has at most one."""

    __tablename__ = "family_setups"
    __table_args__ = (
        sa.UniqueConstraint("set_up_by", "client_request_id", name=_DUPLICATE_REQUEST),
    )

    elder_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        # CASCADE: the row means nothing without the elder.
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    set_up_by: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        # SET NULL: removing the family member must not remove the elder they set up.
        sa.ForeignKey("users.id", ondelete="SET NULL"),
    )
    client_request_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    # NULL means no photo was agreed to; a photo upload needs this set.
    photo_consent_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


class SetupRefused(Exception):
    """A rule about WHO or WHERE refused the setup; nothing was stored."""


class NotYourCircle(SetupRefused):
    """A circle that does not exist, or that the setter is not a member of. One answer for both, so
    the route cannot be used to find out which circles exist."""


class NoGroupCircle(SetupRefused):
    """Every circle named is an announcement circle: the elder would see nobody."""


class DailyLimitReached(SetupRefused):
    """This person has already set up as many people as the daily limit allows."""


class ClaimUnavailable(Exception):
    """The setup's claim is not there to renew: the elder has signed in, it expired, or an admin has
    issued a new code. Nobody but an admin can bring one back. The message is the contract's "ask an
    admin"."""


@dataclass(frozen=True)
class SetupResult:
    elder_id: uuid.UUID
    code: str
    expires_at: datetime
    created: bool
    circle_ids: list[uuid.UUID]


def _find(
    session: Session, set_up_by: uuid.UUID, client_request_id: uuid.UUID
) -> FamilySetup | None:
    return session.scalar(
        select(FamilySetup).where(
            FamilySetup.set_up_by == set_up_by,
            FamilySetup.client_request_id == client_request_id,
        )
    )


def _check_circles(session: Session, set_up_by: uuid.UUID, circle_ids: Sequence[uuid.UUID]) -> None:
    mine = dict(
        session.execute(
            select(Circle.id, Circle.kind)
            .join(Membership, Membership.circle_id == Circle.id)
            .where(Membership.user_id == set_up_by, Circle.id.in_(list(circle_ids)))
        ).all()
    )
    if set(mine) != set(circle_ids):
        raise NotYourCircle("not a member of every circle named")
    if "group" not in mine.values():
        raise NoGroupCircle("at least one circle must be a group circle")


def _made_by_the_setup(elder_id: uuid.UUID) -> tuple[sa.ColumnElement[bool], ...]:
    """Conditions true of the claim the elder's setup made, and of no other."""
    set_up_at = select(FamilySetup.created_at).where(FamilySetup.elder_id == elder_id)
    return (
        MemberClaim.user_id == elder_id,
        MemberClaim.created_at == set_up_at.scalar_subquery(),
    )


def holds_setup_claim(session: Session, elder_id: uuid.UUID) -> bool:
    """Whether the setup's own claim is still there: not used, and not replaced by an admin's."""
    found = session.scalar(select(MemberClaim.user_id).where(*_made_by_the_setup(elder_id)))
    return found is not None


def renew_claim(
    session: Session, elder_id: uuid.UUID, *, now: datetime | None = None
) -> tuple[str, datetime]:
    """A new code in place of the one the setup made, with the SAME expiry; ClaimUnavailable if that
    claim is used, expired or replaced by an admin's. One UPDATE ... RETURNING. The caller commits."""
    now = now or datetime.now(UTC)
    code = secrets.token_urlsafe(32)
    expires_at = session.execute(
        update(MemberClaim)
        .where(*_made_by_the_setup(elder_id), MemberClaim.expires_at > now)
        .values(code_hash=hash_code(code))
        .returning(MemberClaim.expires_at)
    ).scalar_one_or_none()
    if expires_at is None:
        raise ClaimUnavailable(ASK_AN_ADMIN)
    return code, expires_at


def _replay(session: Session, setup: FamilySetup, now: datetime) -> SetupResult:
    code, expires_at = renew_claim(session, setup.elder_id, now=now)
    circles = list(
        session.scalars(
            select(Membership.circle_id)
            .where(Membership.user_id == setup.elder_id)
            .order_by(Membership.joined_at, Membership.circle_id)
        )
    )
    return SetupResult(setup.elder_id, code, expires_at, created=False, circle_ids=circles)


def create_setup(
    session: Session,
    *,
    set_up_by: uuid.UUID,
    client_request_id: uuid.UUID,
    name: str,
    preferred_language: str,
    circle_ids: Sequence[uuid.UUID],
    photo_consent: bool,
    now: datetime | None = None,
    daily_limit: int | None = None,
) -> SetupResult:
    """Make the elder, or, for a request id this person already used, renew that elder's code.

    Raises NotYourCircle, NoGroupCircle or DailyLimitReached (nothing stored), or ClaimUnavailable
    when a retry finds the elder already signed in. `daily_limit` counts this person's setups in the
    last 24 hours; a retry of a request already made is never counted (it makes nobody). The count
    and the insert are not one atomic step, so two requests racing at the very edge can both pass:
    a soft limit, which is what it is for. The caller commits (or rolls back)."""
    now = now or datetime.now(UTC)
    circle_ids = list(dict.fromkeys(circle_ids))

    existing = _find(session, set_up_by, client_request_id)
    if existing is not None:
        return _replay(session, existing, now)
    _check_circles(session, set_up_by, circle_ids)
    if (
        daily_limit is not None
        and setups_since(session, set_up_by, now - timedelta(days=1)) >= daily_limit
    ):
        raise DailyLimitReached(f"{daily_limit} people in a day is the most")

    try:
        with session.begin_nested():  # a failure inside takes its own work back
            elder = User(name=name, preferred_language=preferred_language, role="elder")
            session.add(elder)
            session.flush()
            for circle_id in circle_ids:
                session.add(
                    Membership(circle_id=circle_id, user_id=elder.id, role="member", joined_at=now)
                )
            session.add(
                FamilySetup(
                    elder_id=elder.id,
                    set_up_by=set_up_by,
                    client_request_id=client_request_id,
                    photo_consent_at=now if photo_consent else None,
                    created_at=now,
                )
            )
            session.flush()  # the unique index is met HERE, inside the savepoint
            code, expires_at = issue_claim(session, elder.id, now=now)
            session.flush()
    except IntegrityError as exc:
        diag = getattr(exc.orig, "diag", None)
        if getattr(diag, "constraint_name", None) != _DUPLICATE_REQUEST:
            raise
        # Lost a race with the same request: its elder is committed now, so find and renew it.
        winner = _find(session, set_up_by, client_request_id)
        if winner is None:
            raise
        return _replay(session, winner, now)

    return SetupResult(elder.id, code, expires_at, created=True, circle_ids=circle_ids)


def setups_since(session: Session, set_up_by: uuid.UUID, since: datetime) -> int:
    """How many elders this person has set up from `since` on (the daily limit's count)."""
    return int(
        session.scalar(
            select(func.count())
            .select_from(FamilySetup)
            .where(FamilySetup.set_up_by == set_up_by, FamilySetup.created_at >= since)
        )
        or 0
    )

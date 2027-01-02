"""The `admin_actions` table: who did what to whom, as an organisation admin.

A separate module, not more of app/db/models.py, so the feature owns its own
storage. Anything that builds the schema from `Base.metadata` (the test
fixtures' cleanup) sees this table once this module is imported -- the routes
that write it (app/admin_org.py) import it.

Append-only for real, as `moderation_events` is: a trigger (see the migration)
refuses UPDATE, DELETE and TRUNCATE. The one deliberate purge path is a
transaction-local `SET LOCAL app.allow_audit_purge = 'on'` (erasing a person's
data on request; the test fixtures' cleanup). UPDATE is refused even then.

**The one sanctioned rewrite** is `app/erasure.py::_pseudonymise_audit`: when an admin approves a
person's erasure, a row naming them is deleted and written again, same id and time, with the name
replaced, inside that window, which is closed again at once. Nothing else in the application may
open it.

`action` mirrors `contracts/chat/admin_org.py::AdminActionKind`; `details` is
free-form JSON for the contract's `AdminActionOut.details` and must never hold a
token or other secret. `target_id` is null only for `target_type='all_circles'`.
"""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.base import Base
from app.id import generate_uuid7

ADMIN_ACTIONS = (
    "user.create",
    "user.set_role",
    "user.reissue_token",
    "user.issue_claim",
    "circle.create",
    "circle.rename",
    "member.add",
    "member.set_role",
    "member.remove",
    "announcement.publish",
    "admin.promote",
    "session.create",
    "session.cancel",
    "session.rotate_key",
    "session.end",
    "erasure.approve",
    "erasure.decline",
)
TARGET_TYPES = ("user", "circle", "all_circles", "session")


def _in_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class AdminAction(Base):
    __tablename__ = "admin_actions"
    __table_args__ = (
        sa.CheckConstraint(
            f"action IN ({_in_list(ADMIN_ACTIONS)})", name="ck_admin_actions_action"
        ),
        sa.CheckConstraint(
            f"target_type IN ({_in_list(TARGET_TYPES)})", name="ck_admin_actions_target_type"
        ),
        sa.CheckConstraint(
            "(target_type = 'all_circles') = (target_id IS NULL)",
            name="ck_admin_actions_target_id_iff_single_target",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'", name="ck_admin_actions_details_object"
        ),
        sa.Index("ix_admin_actions_created_at_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    admin_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    action: Mapped[str] = mapped_column(sa.Text, nullable=False)
    target_type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    target_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    details: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def record_admin_action(
    session: Session,
    *,
    admin_id: uuid.UUID,
    action: str,
    target_type: str,
    target_id: uuid.UUID | None = None,
    **details: object,
) -> AdminAction:
    """Append one row, in the caller's transaction -- so an action and its log
    line commit or roll back together. The caller commits. Never put a token
    or other secret in `details`."""
    row = AdminAction(
        admin_id=admin_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=details,
    )
    session.add(row)
    session.flush()
    return row


def list_admin_actions(
    session: Session, *, before_id: uuid.UUID | None = None, limit: int = 50
) -> list[AdminAction]:
    """Newest first, keyset-paged on `id` (a UUIDv7, so creation order):
    `before_id` is the oldest id the reader has seen."""
    stmt = select(AdminAction)
    if before_id is not None:
        stmt = stmt.where(AdminAction.id < before_id)
    return list(session.execute(stmt.order_by(AdminAction.id.desc()).limit(limit)).scalars())

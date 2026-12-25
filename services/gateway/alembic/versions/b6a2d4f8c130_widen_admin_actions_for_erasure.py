"""widen admin_actions action CHECK for erasure.approve and erasure.decline

Revision ID: b6a2d4f8c130
Revises: d8f3a2c6e194
Create Date: 2026-12-24 00:00:00.000000

`contracts/chat/admin_org.py` 0.30.0 (Week 15, consent and "my data") added the two audit actions an
admin writes when they decide a person's request to be erased. The gateway's `ADMIN_ACTIONS` carries
them, so a NEW database gets them from the model's own CheckConstraint; a database that already ran
the earlier migrations holds the old list and would refuse the INSERT. This widens it, the same way
f1a7c3e92b05 did for claims. The lists are spelled out, not imported: a migration describes the
schema as it was at this revision.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b6a2d4f8c130"
down_revision: str | Sequence[str] | None = "d8f3a2c6e194"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BEFORE = (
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
)
_AFTER = (*_BEFORE, "erasure.approve", "erasure.decline")


def _in_list(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_constraint("ck_admin_actions_action", "admin_actions", type_="check")
    op.create_check_constraint(
        "ck_admin_actions_action", "admin_actions", f"action IN ({_in_list(_AFTER)})"
    )


def downgrade() -> None:
    """Downgrade schema."""
    # A row already logged with a new name would fail this; the log is append-only, so such a row
    # cannot be removed to make room. Downgrading a database that has decided an erasure fails
    # loudly here rather than silently dropping the rule.
    op.drop_constraint("ck_admin_actions_action", "admin_actions", type_="check")
    op.create_check_constraint(
        "ck_admin_actions_action", "admin_actions", f"action IN ({_in_list(_BEFORE)})"
    )

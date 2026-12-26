"""add family_setups: elders set up from a family member's phone (Week 13)

Revision ID: f2a6c9d3e817
Revises: 7b2f9d4c1a86
Create Date: 2026-12-25

One row per elder set up through `POST /onboarding/family` (app/db/family.py). The elder is the primary
key (CASCADE: the row means nothing without them); `set_up_by` is SET NULL (removing the family member
must not remove the elder); `(set_up_by, client_request_id)` is unique, which is what makes a retry the
same elder. `photo_consent_at` is NULL when no photo was agreed to. No change to `users`:
`users.photo` already exists and will hold the stored photo's id.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "f2a6c9d3e817"
down_revision: str | Sequence[str] | None = "7b2f9d4c1a86"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "family_setups",
        sa.Column(
            "elder_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "set_up_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("client_request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("photo_consent_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "set_up_by",
            "client_request_id",
            name="uq_family_setups_set_up_by_client_request_id",
        ),
    )


def downgrade() -> None:
    op.drop_table("family_setups")

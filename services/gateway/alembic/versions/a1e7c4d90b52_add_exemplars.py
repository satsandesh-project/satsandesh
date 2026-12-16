"""add exemplars: moderator-approved phrases the filter no longer holds

Revision ID: a1e7c4d90b52
Revises: d3a9f1c27b58
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a1e7c4d90b52"
down_revision: str | Sequence[str] | None = "d3a9f1c27b58"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "exemplars",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("label", sa.String(32), nullable=False),
        sa.Column(
            "added_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False
        ),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "source_message_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("messages.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("deactivated_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id")),
        sa.Column("deactivated_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "label IN ('A_DEVOTIONAL', 'B_ORGANIZATIONAL')", name="ck_exemplars_label"
        ),
    )


def downgrade() -> None:
    op.drop_table("exemplars")

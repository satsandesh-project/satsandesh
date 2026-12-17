"""add Thought for the Day: thoughts, renderings, deliveries, and the delivery hour

Revision ID: 7b2f9d4c1a86
Revises: a1e7c4d90b52
Create Date: 2026-12-17

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "7b2f9d4c1a86"
down_revision: str | Sequence[str] | None = "a1e7c4d90b52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _uuid(name: str, *args, **kwargs) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kwargs)


def _time(name: str, **kwargs) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), **kwargs)


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("thought_delivery_hour", sa.Integer, nullable=False, server_default=sa.text("7")),
    )
    op.create_check_constraint(
        "ck_users_thought_delivery_hour", "users", "thought_delivery_hour BETWEEN 0 AND 23"
    )
    op.create_table(
        "thoughts",
        _uuid("id", primary_key=True),
        sa.Column("date", sa.Date, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("source_language", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'draft'")),
        _uuid("created_by", sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        _time("created_at", nullable=False, server_default=sa.func.now()),
        _time("published_at"),
        sa.CheckConstraint("status IN ('draft', 'published')", name="ck_thoughts_status"),
        sa.UniqueConstraint("date", name="uq_thoughts_date"),
    )
    op.create_table(
        "thought_renderings",
        _uuid("thought_id", sa.ForeignKey("thoughts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("language", sa.Text, primary_key=True),
        sa.Column("text", sa.Text, nullable=False),
        _uuid("audio_media_object_id", sa.ForeignKey("media_objects.id", ondelete="SET NULL")),
        sa.Column("degraded_reason", sa.Text),
    )
    op.create_table(
        "thought_deliveries",
        _uuid("id", primary_key=True),
        _uuid("user_id", sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        _uuid("thought_id", sa.ForeignKey("thoughts.id", ondelete="CASCADE"), nullable=False),
        _time("due_at", nullable=False),
        _time("delivered_at"),
        sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'pending'")),
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'skipped')", name="ck_thought_deliveries_status"
        ),
        sa.UniqueConstraint("user_id", "thought_id", name="uq_thought_deliveries_user_thought"),
    )


def downgrade() -> None:
    op.drop_table("thought_deliveries")
    op.drop_table("thought_renderings")
    op.drop_table("thoughts")
    op.drop_constraint("ck_users_thought_delivery_hour", "users")
    op.drop_column("users", "thought_delivery_hour")

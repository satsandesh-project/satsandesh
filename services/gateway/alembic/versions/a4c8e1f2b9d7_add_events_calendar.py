"""add the festival and event calendar: events, event_texts, event_deliveries (Week 14)

Revision ID: a4c8e1f2b9d7
Revises: 7b2f9d4c1a86
Create Date: 2026-12-26

See app/db/events.py. `circle_id` CASCADE (a circle's event means nothing without the circle),
`created_by` RESTRICT (an admin's events are the organisation's record), deliveries CASCADE with the
event and with the person, and the audio reference SET NULL so the media sweep cannot break a row.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a4c8e1f2b9d7"
down_revision: str | Sequence[str] | None = "7b2f9d4c1a86"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _uuid(name: str, *args, **kwargs) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kwargs)


def _time(name: str, **kwargs) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), **kwargs)


def upgrade() -> None:
    op.create_table(
        "events",
        _uuid("id", primary_key=True),
        sa.Column("date", sa.Date, nullable=False),
        sa.Column("start_time", sa.Time),
        sa.Column("place", sa.Text),
        _uuid("circle_id", sa.ForeignKey("circles.id", ondelete="CASCADE")),
        sa.Column("reminder_text", sa.Text, nullable=False),
        sa.Column("text_version", sa.Integer, nullable=False, server_default=sa.text("1")),
        _time("reminder_due_at", nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'draft'")),
        _uuid("created_by", sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        _time("created_at", nullable=False, server_default=sa.func.now()),
        _time("published_at"),
        _time("reminded_at"),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'cancelled')", name="ck_events_status"
        ),
    )
    op.create_index("ix_events_date", "events", ["date", "start_time"])
    op.create_table(
        "event_texts",
        _uuid("event_id", sa.ForeignKey("events.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("language", sa.Text, primary_key=True),
        sa.Column("title", sa.Text),
        sa.Column("text", sa.Text),
        _uuid("audio_media_object_id", sa.ForeignKey("media_objects.id", ondelete="SET NULL")),
        sa.Column("degraded_reason", sa.Text),
        sa.CheckConstraint("language IN ('en', 'te', 'hi')", name="ck_event_texts_language"),
    )
    op.create_table(
        "event_deliveries",
        _uuid("id", primary_key=True),
        _uuid("event_id", sa.ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
        _uuid("user_id", sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'pending'")),
        _time("delivered_at"),
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'skipped')", name="ck_event_deliveries_status"
        ),
        sa.UniqueConstraint("event_id", "user_id", name="uq_event_deliveries_event_user"),
    )


def downgrade() -> None:
    op.drop_table("event_deliveries")
    op.drop_table("event_texts")
    op.drop_index("ix_events_date", table_name="events")
    op.drop_table("events")

"""add appeals and the 72-hour quarantine: appeals, messages.quarantine_until, messages.purged_at

Revision ID: 9c4e7a1b3d52
Revises: 7b2f9d4c1a86
Create Date: 2026-12-24

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "9c4e7a1b3d52"
down_revision: str | Sequence[str] | None = "7b2f9d4c1a86"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KIND_PAYLOAD = (
    "(kind = 'text' AND text IS NOT NULL) OR (kind = 'voice' AND original_media_ref IS NOT NULL)"
)
# A purged message keeps its row (the moderation trail points at it) but not its content.
NEW_KIND_PAYLOAD = "purged_at IS NOT NULL OR " + OLD_KIND_PAYLOAD


def _uuid(name: str, *args, **kwargs) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kwargs)


def _time(name: str, **kwargs) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), **kwargs)


def upgrade() -> None:
    op.add_column("messages", _time("quarantine_until"))
    op.add_column("messages", _time("purged_at"))
    # Messages already held or blocked get the full 72 hours from now: nobody loses an original
    # the day this ships.
    op.execute(
        "UPDATE messages SET quarantine_until = now() + interval '72 hours' "
        "WHERE status IN ('held', 'blocked') AND deleted_at IS NULL"
    )
    op.drop_constraint("ck_messages_kind_payload", "messages")
    op.create_check_constraint("ck_messages_kind_payload", "messages", NEW_KIND_PAYLOAD)
    op.create_index(
        "ix_messages_quarantine_until",
        "messages",
        ["quarantine_until"],
        postgresql_where=sa.text("quarantine_until IS NOT NULL AND purged_at IS NULL"),
    )
    op.create_table(
        "appeals",
        _uuid("id", primary_key=True),
        _uuid("message_id", sa.ForeignKey("messages.id", ondelete="RESTRICT"), nullable=False),
        _uuid("appellant_id", sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'open'")),
        _time("created_at", nullable=False, server_default=sa.func.now()),
        _time("resolved_at"),
        _uuid("resolved_by", sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("resolution_note", sa.Text),
        sa.Column("outcome_notice", sa.Text),
        sa.Column("outcome_notice_language", sa.Text),
        sa.CheckConstraint("status IN ('open', 'upheld', 'overturned')", name="ck_appeals_status"),
        sa.CheckConstraint("length(reason) BETWEEN 1 AND 1000", name="ck_appeals_reason_length"),
        sa.CheckConstraint(
            "(status = 'open') = (resolved_at IS NULL) "
            "AND (status = 'open') = (resolved_by IS NULL)",
            name="ck_appeals_resolved_iff_not_open",
        ),
        # One appeal per message, whatever its outcome (the contract's rule).
        sa.UniqueConstraint("message_id", name="uq_appeals_message_id"),
    )
    op.create_index(
        "ix_appeals_open_by_age",
        "appeals",
        ["created_at"],
        postgresql_where=sa.text("status = 'open'"),
    )


def downgrade() -> None:
    # A purged message has neither text nor media, which the old constraint refuses, and there is
    # nothing left to put back. Say so before changing anything, not halfway through.
    purged = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM messages WHERE purged_at IS NOT NULL")
    )
    if purged:
        raise RuntimeError(
            f"Cannot downgrade: {purged} message(s) had their content deleted by the 72-hour "
            "purge, and the older schema does not allow a message with no content. Restore from a "
            "backup taken before the first purge, or stay on this version."
        )
    op.drop_index("ix_appeals_open_by_age", "appeals")
    op.drop_table("appeals")
    op.drop_index("ix_messages_quarantine_until", "messages")
    op.drop_constraint("ck_messages_kind_payload", "messages")
    op.create_check_constraint("ck_messages_kind_payload", "messages", OLD_KIND_PAYLOAD)
    op.drop_column("messages", "purged_at")
    op.drop_column("messages", "quarantine_until")

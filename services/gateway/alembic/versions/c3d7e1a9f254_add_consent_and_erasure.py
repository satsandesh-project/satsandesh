"""add consent, the saved consent wording, erasure requests, and users.erased_at

Revision ID: c3d7e1a9f254
Revises: b6a2d4f8c130
Create Date: 2026-12-24 00:00:00.000000

Week 15 (contracts/chat/consent.py, contracts/chat/mydata.py).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID as PGUUID

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3d7e1a9f254"
down_revision: str | Sequence[str] | None = "b6a2d4f8c130"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Nothing changes for anyone until they agree to, or ask for, something."""
    op.add_column("users", sa.Column("erased_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "consents",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            PGUUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column(
            "accepted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("user_id", "version", name="uq_consents_user_version"),
    )

    op.create_table(
        "consent_texts",
        sa.Column("version", sa.Text(), primary_key=True),
        sa.Column("language", sa.Text(), primary_key=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("audio_key", sa.Text(), nullable=True),
        sa.Column("audio_format", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )

    op.create_table(
        "erasure_requests",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            PGUUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "decided_by",
            PGUUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'declined', 'withdrawn')",
            name="ck_erasure_requests_status",
        ),
        sa.CheckConstraint(
            "(status = 'pending') = (decided_at IS NULL)", name="ck_erasure_requests_decided"
        ),
    )
    op.create_index(
        "uq_erasure_requests_one_pending",
        "erasure_requests",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    """Downgrade schema. Loses every agreement, saved wording and erasure request."""
    op.drop_index("uq_erasure_requests_one_pending", table_name="erasure_requests")
    op.drop_table("erasure_requests")
    op.drop_table("consent_texts")
    op.drop_table("consents")
    op.drop_column("users", "erased_at")

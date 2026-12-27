"""add event_deliveries.retries_used: push retries already begun, so none is begun twice

Revision ID: e3b7c5a90d14
Revises: a4c8e1f2b9d7
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e3b7c5a90d14"
down_revision: str | Sequence[str] | None = "a4c8e1f2b9d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "event_deliveries",
        sa.Column("retries_used", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("event_deliveries", "retries_used")

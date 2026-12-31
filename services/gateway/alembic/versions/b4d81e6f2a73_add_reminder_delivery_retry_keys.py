"""add satsang_reminder_deliveries.retry_keys: the devices a reminder still has to reach

Revision ID: b4d81e6f2a73
Revises: c8f2a6d41e93
Create Date: 2026-12-27 00:00:00.000000

A push service that answers 429 or 5xx, or cannot be connected to, turns away one device, not the
person: the retry has to know which devices are left, or it sends the reminder again to the others.
NULL (every row that already exists) means every device.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4d81e6f2a73"
down_revision: str | Sequence[str] | None = "c8f2a6d41e93"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "satsang_reminder_deliveries",
        sa.Column("retry_keys", postgresql.ARRAY(sa.Text()), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("satsang_reminder_deliveries", "retry_keys")

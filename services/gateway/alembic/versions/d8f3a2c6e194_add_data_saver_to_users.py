"""add users.data_saver (low-bandwidth mode)

Revision ID: d8f3a2c6e194
Revises: 9c4e7a1b3d52
Create Date: 2026-12-24 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d8f3a2c6e194"
down_revision: str | Sequence[str] | None = "9c4e7a1b3d52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Everyone starts with the switch off, so nothing changes until someone turns it on."""
    op.add_column(
        "users",
        sa.Column("data_saver", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("users", "data_saver")

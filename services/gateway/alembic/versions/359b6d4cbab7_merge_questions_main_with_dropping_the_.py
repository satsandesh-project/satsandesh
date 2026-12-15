"""merge questions (main) with dropping the bhajan rooms tables

Revision ID: 359b6d4cbab7
Revises: e5b8c3a1d704, 6b1d8e4a3f20
Create Date: 2026-12-14 15:29:30.776160

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "359b6d4cbab7"
down_revision: str | Sequence[str] | None = ("e5b8c3a1d704", "6b1d8e4a3f20")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""


def downgrade() -> None:
    """Downgrade schema."""

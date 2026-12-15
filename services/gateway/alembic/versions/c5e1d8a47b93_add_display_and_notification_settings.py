"""add display and notification settings to users

Revision ID: c5e1d8a47b93
Revises: e5b8c3a1d704
Create Date: 2026-12-15 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c5e1d8a47b93"
down_revision: str | Sequence[str] | None = "e5b8c3a1d704"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOTIFY = ("notify_direct", "notify_circle", "notify_announcements", "notify_satsang")


def upgrade() -> None:
    """Every existing user gets the normal look and every notification on."""
    op.add_column(
        "users",
        sa.Column("high_contrast", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "users",
        sa.Column("font_scale", sa.Integer(), nullable=False, server_default=sa.text("100")),
    )
    for name in _NOTIFY:
        op.add_column(
            "users", sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.true())
        )
    op.create_check_constraint("ck_users_font_scale", "users", "font_scale BETWEEN 100 AND 200")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("ck_users_font_scale", "users", type_="check")
    for name in _NOTIFY:
        op.drop_column("users", name)
    op.drop_column("users", "font_scale")
    op.drop_column("users", "high_contrast")

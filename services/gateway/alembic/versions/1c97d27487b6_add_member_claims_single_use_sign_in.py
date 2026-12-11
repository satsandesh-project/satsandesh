"""add member_claims: single-use sign-in codes

Revision ID: 1c97d27487b6
Revises: 8e3234dc9fc8
Create Date: 2026-12-10 00:00:00.000000

The table behind `POST /admin/users/{id}/claim` and `POST /onboarding/claim`
(contracts/chat/claims.py, contracts 0.8.0; app/db/claims.py). One row per
person (`user_id` is the key, so issuing a new code replaces the old one in one
upsert), holding only the SHA-256 of the code and when it expires. Redeeming
deletes the row. `admin_actions` already accepts `user.issue_claim`
(f1a7c3e92b05), so nothing else changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "1c97d27487b6"
down_revision: str | Sequence[str] | None = "8e3234dc9fc8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "member_claims",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("code_hash", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
        sa.UniqueConstraint("code_hash"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("member_claims")

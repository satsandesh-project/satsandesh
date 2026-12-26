"""The tables for the Curated Sharing Library (contracts/chat/library.py).

- `library_items`: an image, greeting or bhajan an admin added, and its approval. An image or
  greeting points at a file of the library's own (`media_ref`); a bhajan points at a karaoke
  song and holds no file.
- `library_files`: what was uploaded, and where MediaStorage put it. Not `media_objects`,
  whose files the retention sweep deletes.
"""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import karaoke  # noqa: F401 -- registers karaoke_songs, the foreign key's target
from app.db.base import Base
from app.id import generate_uuid7


class LibraryItem(Base):
    __tablename__ = "library_items"
    __table_args__ = (
        sa.CheckConstraint(
            "(kind IN ('image', 'greeting')"
            " AND media_ref IS NOT NULL AND karaoke_song_id IS NULL)"
            " OR (kind = 'bhajan' AND karaoke_song_id IS NOT NULL AND media_ref IS NULL)",
            name="ck_library_items_kind_target",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    kind: Mapped[str] = mapped_column(sa.Text, nullable=False)
    # Language code -> title.
    titles: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)
    category: Mapped[str] = mapped_column(sa.Text, nullable=False)
    media_ref: Mapped[str | None] = mapped_column(sa.Text)
    karaoke_song_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("karaoke_songs.id", ondelete="RESTRICT")
    )
    approved: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.false())
    # A string, as in the contract.
    approved_by: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
    )


class LibraryFile(Base):
    __tablename__ = "library_files"

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=generate_uuid7
    )
    content_type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(sa.Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )

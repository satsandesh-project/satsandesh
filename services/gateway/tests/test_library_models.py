"""The library_items check constraint: what each kind may point at (app/db/library.py)."""

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.karaoke import KaraokeSong
from app.db.library import LibraryItem
from app.db.models import User

CONSTRAINT = "ck_library_items_kind_target"


def _song(db_session):
    admin = User(name="Asha", preferred_language="hi", role="admin")
    db_session.add(admin)
    db_session.flush()
    song = KaraokeSong(
        title="Govinda", language="hi", duration_s=60.0, lines=[], created_by=admin.id
    )
    db_session.add(song)
    db_session.flush()
    return song


def _add(db_session, kind, **target):
    item = LibraryItem(kind=kind, titles={"en": "Title"}, category="Festivals", **target)
    db_session.add(item)
    db_session.commit()
    return item


def test_accepts_an_image_with_only_a_file(db_session):
    item = _add(db_session, "image", media_ref="library:abc")
    assert item.approved is False


def test_accepts_a_bhajan_with_only_a_song(db_session):
    song = _song(db_session)
    item = _add(db_session, "bhajan", karaoke_song_id=song.id)
    assert item.media_ref is None


def test_rejects_an_image_with_a_song(db_session):
    song = _song(db_session)
    with pytest.raises(IntegrityError, match=CONSTRAINT):
        _add(db_session, "image", media_ref="library:abc", karaoke_song_id=song.id)


def test_rejects_a_bhajan_with_a_file(db_session):
    song = _song(db_session)
    with pytest.raises(IntegrityError, match=CONSTRAINT):
        _add(db_session, "bhajan", media_ref="library:abc", karaoke_song_id=song.id)

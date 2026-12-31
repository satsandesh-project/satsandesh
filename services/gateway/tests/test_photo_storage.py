"""Where a profile photo lives and how it is replaced (app/photos.py), against a real database.

What must hold, each a test below:
- `users.photo` holds the stored photo's ID, never a path or a URL, and no `media_objects` row is made
  (that table is for voice notes: transcribed, and deleted after 30 days by app/retention.py);
- replacing writes the new file, commits the row, THEN deletes the old file, so a failure half way
  never leaves a person pointing at a file that is gone;
- a 60-day-old photo survives the retention sweep, which is the whole reason photos have their own
  folder and no `media_objects` row;
- a bad upload changes nothing.
"""

import io
import os
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import func, select

from app import photos
from app.config import get_settings
from app.db.models import MediaObject
from app.db.models import User as DbUser
from app.retention import sweep_expired_media

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _jpeg(color=(200, 30, 30), size=(640, 480)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


def _user(db_session, name="Kamala Devi"):
    user = DbUser(name=name, preferred_language="te", role="elder")
    db_session.add(user)
    db_session.commit()
    return user


def _folder() -> Path:
    return Path(get_settings().MEDIA_STORAGE_ROOT) / "profile-photos"


def _files() -> set[str]:
    return {p.name for p in _folder().glob("*")} if _folder().exists() else set()


@pytest.fixture(autouse=True)
def _empty_folder():
    folder = _folder()
    if folder.exists():
        for p in folder.glob("*"):
            p.unlink()
    yield


def test_the_photo_lives_in_its_own_folder_under_the_media_root_and_the_row_holds_its_id(
    db_session,
):
    user = _user(db_session)
    photo_id = photos.store_photo(db_session, user.id, _jpeg())

    db_session.expire_all()
    assert db_session.get(DbUser, user.id).photo == photo_id
    assert UUID_RE.match(photo_id), "an id, never a path or a URL"
    assert "/" not in photo_id and "\\" not in photo_id and "." not in photo_id
    assert _files() == {f"{photo_id}.bin"}
    assert _folder().parent == Path(get_settings().MEDIA_STORAGE_ROOT)
    stored = Image.open(io.BytesIO(photos.read_photo(photo_id)))
    assert stored.format == "JPEG" and stored.size == (512, 512)


def test_no_media_objects_row_is_made(db_session):
    user = _user(db_session)
    photos.store_photo(db_session, user.id, _jpeg())
    assert db_session.scalar(select(func.count()).select_from(MediaObject)) == 0


def test_replacing_writes_the_new_file_then_removes_the_old_one(db_session):
    user = _user(db_session)
    first = photos.store_photo(db_session, user.id, _jpeg((255, 0, 0)))
    second = photos.store_photo(db_session, user.id, _jpeg((0, 0, 255)))

    assert second != first
    db_session.expire_all()
    assert db_session.get(DbUser, user.id).photo == second
    assert _files() == {f"{second}.bin"}
    assert photos.read_photo(first) is None


def test_if_the_commit_fails_the_old_photo_stays_and_the_new_file_is_cleaned_up(
    db_session, monkeypatch
):
    user = _user(db_session)
    first = photos.store_photo(db_session, user.id, _jpeg())

    def broken_commit():
        raise RuntimeError("the database went away")

    monkeypatch.setattr(db_session, "commit", broken_commit)
    with pytest.raises(RuntimeError):
        photos.store_photo(db_session, user.id, _jpeg((0, 255, 0)))
    monkeypatch.undo()
    db_session.rollback()

    assert db_session.get(DbUser, user.id).photo == first
    assert _files() == {f"{first}.bin"}, "no orphan file, and the old one is still there"


def test_removing_clears_the_row_and_the_file_and_removing_none_is_fine(db_session):
    user = _user(db_session)
    photo_id = photos.store_photo(db_session, user.id, _jpeg())

    photos.remove_photo(db_session, user.id)
    db_session.expire_all()
    assert db_session.get(DbUser, user.id).photo is None
    assert _files() == set() and photos.read_photo(photo_id) is None

    photos.remove_photo(db_session, user.id)  # nothing to remove: no error


def test_a_bad_upload_changes_nothing(db_session):
    user = _user(db_session)
    first = photos.store_photo(db_session, user.id, _jpeg())
    with pytest.raises(HTTPException) as err:
        photos.store_photo(db_session, user.id, b"a text file renamed .jpg")
    assert err.value.status_code == 422
    db_session.expire_all()
    assert db_session.get(DbUser, user.id).photo == first
    assert _files() == {f"{first}.bin"}


def test_an_unknown_person_gets_no_file(db_session):
    with pytest.raises(LookupError):
        photos.store_photo(db_session, uuid.uuid4(), _jpeg())
    assert _files() == set()


def test_a_60_day_old_photo_survives_the_retention_sweep(db_session):
    """The sweep deletes by `media_objects` rows. A photo has none, so it is out of its reach: the
    test ages the file itself, adds a voice note the sweep DOES take (proving it ran), and checks."""
    user = _user(db_session)
    photo_id = photos.store_photo(db_session, user.id, _jpeg())
    sixty_days_ago = time.time() - 60 * 86400
    path = _folder() / f"{photo_id}.bin"
    os.utime(path, (sixty_days_ago, sixty_days_ago))

    old_note = MediaObject(
        id=uuid.uuid4(),
        author_id=user.id,
        format="wav_pcm16",
        sha256_hex=uuid.uuid4().hex,
        size_bytes=10,
        duration_ms=1000,
        created_at=datetime.now(UTC) - timedelta(days=61),
    )
    db_session.add(old_note)
    db_session.commit()
    note_id = str(old_note.id)

    swept = sweep_expired_media(retention_days=30)

    assert note_id in swept, "the sweep did run, and it did take the old voice note"
    assert path.exists() and photos.read_photo(photo_id) is not None
    db_session.expire_all()
    assert db_session.get(DbUser, user.id).photo == photo_id

"""A bhajan whose song has no recording cannot be approved, and elders never see one."""

import pytest
from fastapi.testclient import TestClient

from app.db.base import get_db
from app.db.karaoke import KaraokeSong
from app.db.library import LibraryItem
from app.db.models import User as DbUser
from app.main import app
from app.tokens import issue_token


@pytest.fixture
def client(db_session):
    app.dependency_overrides[get_db] = lambda: db_session
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def admin(db_session):
    user = DbUser(name="Asha", preferred_language="hi", role="admin")
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture
def headers(admin):
    return {"Authorization": f"Bearer {issue_token(admin.id)}"}


@pytest.fixture
def song(db_session, admin):
    row = KaraokeSong(
        title="Govinda", language="hi", duration_s=60.0, lines=[], created_by=admin.id
    )
    db_session.add(row)
    db_session.commit()
    return row


def _record(db_session, song):
    song.audio, song.audio_type = b"OggS", "audio/ogg"
    db_session.commit()


def _create(client, headers, song):
    body = {
        "kind": "bhajan",
        "titles": {"en": "Govinda"},
        "category": "Daily",
        "karaoke_song_id": str(song.id),
    }
    made = client.post("/admin/library", json=body, headers=headers)
    assert made.status_code == 201, made.text
    return made.json()["item"]


def _patch(client, headers, item_id, body):
    return client.patch(f"/admin/library/{item_id}", json=body, headers=headers)


def _elder_ids(client, headers, query=""):
    made = client.get("/library/items" + query, headers=headers)
    assert made.status_code == 200, made.text
    return [item["id"] for item in made.json()["items"]]


def test_creating_an_unapproved_bhajan_without_a_recording_is_allowed(client, headers, song):
    assert _create(client, headers, song)["approved"] is False


def test_approving_without_a_recording_is_refused_and_changes_nothing(
    client, db_session, headers, song
):
    item_id = _create(client, headers, song)["id"]
    refused = _patch(client, headers, item_id, {"approved": True, "category": "Festivals"})
    assert refused.status_code == 409
    assert refused.json() == {"detail": "The song has no recording yet"}
    db_session.rollback()
    row = db_session.get(LibraryItem, item_id)
    assert (row.approved, row.approved_by, row.category) == (False, None, "Daily")


def test_approving_works_once_the_recording_exists(client, db_session, headers, song):
    item_id = _create(client, headers, song)["id"]
    assert _patch(client, headers, item_id, {"approved": True}).status_code == 409
    _record(db_session, song)
    approved = _patch(client, headers, item_id, {"approved": True})
    assert approved.status_code == 200, approved.text
    assert approved.json()["item"]["approved"] is True
    assert _elder_ids(client, headers) == [item_id]


@pytest.mark.parametrize("query", ["", "?kind=bhajan"])
def test_the_elder_list_never_has_a_bhajan_without_a_recording(
    client, db_session, headers, song, query
):
    # Written straight to the table: approved before the rule existed.
    row = LibraryItem(
        kind="bhajan",
        titles={"en": "Govinda"},
        category="Daily",
        approved=True,
        karaoke_song_id=song.id,
    )
    db_session.add(row)
    db_session.commit()
    assert _elder_ids(client, headers, query) == []
    _record(db_session, song)
    assert _elder_ids(client, headers, query) == [str(row.id)]

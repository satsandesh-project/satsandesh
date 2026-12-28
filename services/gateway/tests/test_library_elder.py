"""`GET /library/items`, the elders' list (app/library.py), through the real app and Postgres."""

import logging
import uuid

import pytest
from contracts.chat.library import LibraryElderList
from fastapi.testclient import TestClient

from app.db.base import get_db
from app.db.karaoke import KaraokeSong
from app.db.library import LibraryFile, LibraryItem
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


def _user(db_session, role):
    user = DbUser(name=role, preferred_language="hi", role=role)
    db_session.add(user)
    db_session.commit()
    return user


def _as(user):
    return {"Authorization": f"Bearer {issue_token(user.id)}"}


@pytest.fixture
def admin(db_session):
    return _user(db_session, "admin")


@pytest.fixture
def elder(db_session):
    return _user(db_session, "elder")


def _file(db_session, content_type="image/png") -> str:
    file = LibraryFile(content_type=content_type, size_bytes=3, storage_key="k")
    db_session.add(file)
    db_session.commit()
    return f"library:{file.id}"


def _item(db_session, kind="image", approved=True, **target) -> str:
    if kind != "bhajan":
        target.setdefault("media_ref", _file(db_session))
    item = LibraryItem(
        kind=kind, titles={"en": "Secret title"}, category="Daily", approved=approved, **target
    )
    db_session.add(item)
    db_session.commit()
    return str(item.id)


def _bhajan(db_session, admin) -> str:
    song = KaraokeSong(
        title="G",
        language="hi",
        duration_s=60.0,
        lines=[],
        created_by=admin.id,
        audio=b"OggS",
        audio_type="audio/ogg",
    )
    db_session.add(song)
    db_session.commit()
    return _item(db_session, "bhajan", karaoke_song_id=song.id)


def _list(client, who, query=""):
    made = client.get("/library/items" + query, headers=_as(who))
    assert made.status_code == 200, made.text
    return made.json()["items"]


def _ids(client, who, query=""):
    return [item["id"] for item in _list(client, who, query)]


@pytest.mark.parametrize("role", ["elder", "admin", "moderator"])
def test_everyone_sees_only_approved_items_newest_first(client, db_session, role):
    older = _item(db_session)
    _item(db_session, approved=False)
    newer = _item(db_session)
    assert _ids(client, _user(db_session, role)) == [newer, older]


def test_a_withdrawn_item_disappears(client, db_session, admin, elder):
    item_id = _item(db_session)
    assert _ids(client, elder) == [item_id]
    url = f"/admin/library/{item_id}"
    assert client.patch(url, json={"approved": False}, headers=_as(admin)).status_code == 200
    assert _ids(client, elder) == []


def test_one_kind_can_be_asked_for(client, db_session, admin, elder):
    made = {
        "image": _item(db_session),
        "greeting": _item(db_session, "greeting"),
        "bhajan": _bhajan(db_session, admin),
    }
    for kind, item_id in made.items():
        assert _ids(client, elder, f"?kind={kind}") == [item_id]
    refused = client.get("/library/items?kind=video", headers=_as(elder))
    assert refused.status_code == 422


def test_signing_in_is_required(client, db_session):
    _item(db_session)
    assert client.get("/library/items").status_code == 401


@pytest.mark.parametrize(
    ("kind", "content_type", "expected"),
    [("image", t, "image") for t in ("image/jpeg", "image/png", "image/webp")]
    + [("greeting", t, "image") for t in ("image/jpeg", "image/png", "image/webp")]
    + [("greeting", t, "audio") for t in ("audio/mpeg", "audio/ogg", "audio/mp4", "audio/webm")],
)
def test_the_media_type_is_the_files(client, db_session, elder, kind, content_type, expected):
    _item(db_session, kind, media_ref=_file(db_session, content_type))
    assert [item["media_type"] for item in _list(client, elder)] == [expected]


def test_the_answer_fits_the_contract_and_says_nothing_of_approval(
    client, db_session, admin, elder
):
    _bhajan(db_session, admin)
    body = client.get("/library/items", headers=_as(elder)).json()
    listed = LibraryElderList.model_validate(body)
    assert [(i.media_type, i.media_ref) for i in listed.items] == [(None, None)]
    assert set(body["items"][0]) == {
        "id", "kind", "titles", "category", "media_ref", "karaoke_song_id", "media_type",
    }  # fmt: skip


def test_an_item_whose_file_row_is_gone_is_left_out(client, db_session, elder, caplog):
    kept = _item(db_session)
    lost = _item(db_session, media_ref=f"library:{uuid.uuid4()}")
    with caplog.at_level(logging.WARNING, logger="app.library"):
        assert _ids(client, elder) == [kept]
    lines = [r.getMessage() for r in caplog.records if r.name == "app.library"]
    assert lines == [f"library item {lost} left out: its file row is missing"]

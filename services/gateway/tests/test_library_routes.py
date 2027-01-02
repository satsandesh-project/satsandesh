"""The admin library routes (app/library.py) against a real Postgres.

The router is mounted on an app of the test's own: app/main.py does not include it yet.
"""

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db.base import get_db
from app.db.karaoke import KaraokeSong
from app.db.library import LibraryFile
from app.db.models import User as DbUser
from app.library import router
from app.tokens import issue_token


@pytest.fixture
def client(db_session):
    test_app = FastAPI()
    test_app.include_router(router)
    test_app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(test_app) as test_client:
        yield test_client


def _user(db_session, name, role):
    user = DbUser(name=name, preferred_language="hi", role=role)
    db_session.add(user)
    db_session.commit()
    return user


def _as(user):
    return {"Authorization": f"Bearer {issue_token(user.id)}"}


@pytest.fixture
def admin(db_session):
    return _user(db_session, "Asha", "admin")


def _file(db_session, content_type="image/png") -> str:
    file = LibraryFile(content_type=content_type, size_bytes=3, storage_key="k")
    db_session.add(file)
    db_session.commit()
    return f"library:{file.id}"


def _song(db_session, admin) -> str:
    song = KaraokeSong(
        title="Govinda", language="hi", duration_s=60.0, lines=[], created_by=admin.id
    )
    db_session.add(song)
    db_session.commit()
    return str(song.id)


def _body(kind="image", **over):
    return {"kind": kind, "titles": {"en": "Title"}, "category": "Festivals", **over}


def _add(client, who, body):
    return client.post("/admin/library", json=body, headers=_as(who))


def _patch(client, who, item_id, body):
    return client.patch(f"/admin/library/{item_id}", json=body, headers=_as(who))


def _image(client, admin, db_session) -> dict:
    made = _add(client, admin, _body(media_ref=_file(db_session)))
    assert made.status_code == 201, made.text
    return made.json()["item"]


def _listed(client, who) -> list[dict]:
    return client.get("/admin/library", headers=_as(who)).json()["items"]


ROUTES = [
    ("get", "/admin/library", None),
    ("post", "/admin/library", _body(media_ref="library:x")),
    ("patch", f"/admin/library/{uuid.uuid4()}", {"approved": True}),
]


@pytest.mark.parametrize(("method", "url", "body"), ROUTES)
def test_a_non_admin_is_refused(client, db_session, method, url, body):
    for role in ("elder", "moderator"):
        headers = _as(_user(db_session, role, role))
        assert client.request(method, url, json=body, headers=headers).status_code == 403
    assert client.request(method, url, json=body).status_code == 401
    legacy = {"Authorization": f"Bearer {_user(db_session, 'Old', 'admin').id}"}
    assert client.request(method, url, json=body, headers=legacy).status_code == 401


@pytest.mark.parametrize(
    ("kind", "content_type"),
    [("image", "image/png"), ("greeting", "image/jpeg"), ("greeting", "audio/mpeg")],
)
def test_adds_a_file_item_unapproved(client, db_session, admin, kind, content_type):
    ref = _file(db_session, content_type)
    made = _add(client, admin, _body(kind, media_ref=ref))
    assert made.status_code == 201, made.text
    item = made.json()["item"]
    assert (item["kind"], item["media_ref"], item["karaoke_song_id"]) == (kind, ref, None)
    assert item["approved"] is False and item["approved_by"] is None
    assert _listed(client, admin) == [item]


def test_adds_a_bhajan(client, db_session, admin):
    song_id = _song(db_session, admin)
    made = _add(client, admin, _body("bhajan", karaoke_song_id=song_id))
    assert made.status_code == 201, made.text
    item = made.json()["item"]
    assert (item["karaoke_song_id"], item["media_ref"], item["approved"]) == (song_id, None, False)


@pytest.mark.parametrize(
    "case",
    [
        "no titles", "no media_ref", "unknown file", "not a library ref", "audio as image",
        "image with song", "bhajan no song", "bhajan unknown song", "bhajan with file",
    ],
)  # fmt: skip
def test_refuses_a_bad_new_item(client, db_session, admin, case):
    image, song = _file(db_session), _song(db_session, admin)
    body = {
        "no titles": _body(titles={}, media_ref=image),
        "no media_ref": _body(),
        "unknown file": _body("greeting", media_ref=f"library:{uuid.uuid4()}"),
        "not a library ref": _body(media_ref=image.replace("library:", "media:")),
        "audio as image": _body(media_ref=_file(db_session, "audio/mpeg")),
        "image with song": _body(media_ref=image, karaoke_song_id=song),
        "bhajan no song": _body("bhajan"),
        "bhajan unknown song": _body("bhajan", karaoke_song_id=str(uuid.uuid4())),
        "bhajan with file": _body("bhajan", karaoke_song_id=song, media_ref=image),
    }[case]
    assert _add(client, admin, body).status_code == 422
    assert _listed(client, admin) == []


def test_a_patch_replaces_all_titles_and_changes_category(client, db_session, admin):
    item = _image(client, admin, db_session)
    changes = {"titles": {"te": "శీర్షిక"}, "category": "Daily"}
    saved = _patch(client, admin, item["id"], changes).json()["item"]
    assert (saved["titles"], saved["category"]) == (changes["titles"], "Daily")
    assert _listed(client, admin) == [saved]


@pytest.mark.parametrize(
    "change",
    [{"kind": "greeting"}, {"media_ref": "library:x"}, {"karaoke_song_id": None}],
)
def test_what_an_item_points_at_cannot_change(client, db_session, admin, change):
    item = _image(client, admin, db_session)
    refused = _patch(client, admin, item["id"], {"category": "Daily", **change})
    assert refused.status_code == 422
    assert _listed(client, admin) == [item]


@pytest.mark.parametrize("item_id", ["nothing", str(uuid.uuid4())])
def test_patching_an_unknown_item_is_404(client, admin, item_id):
    assert _patch(client, admin, item_id, {"approved": True}).status_code == 404


def test_approving_again_keeps_the_first_approver(client, db_session, admin):
    other = _user(db_session, "Ravi", "admin")
    item_id = _image(client, admin, db_session)["id"]

    def approve(who, value=True):
        saved = _patch(client, who, item_id, {"approved": value}).json()["item"]
        return saved["approved"], saved["approved_by"]

    assert approve(admin) == (True, str(admin.id))
    assert approve(other) == (True, str(admin.id))
    assert approve(other, False) == (False, None)
    assert approve(other) == (True, str(admin.id))


def test_lists_newest_first_whether_approved_or_not(client, db_session, admin):
    first, second, third, fourth = (_image(client, admin, db_session)["id"] for _ in range(4))
    for item_id in (second, fourth):
        _patch(client, admin, item_id, {"approved": True})
    assert [i["id"] for i in _listed(client, admin)] == [fourth, third, second, first]

"""Uploading and fetching library files (app/library.py), through the real app and Postgres.

The pictures are tiny real ones (they are decoded); of the recordings only the signature at the
start is real.
"""

import io
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select

from app import library
from app.db.base import get_db
from app.db.library import LibraryFile
from app.db.models import User as DbUser
from app.main import app
from app.media_storage import LocalDiskMediaStorage
from app.tokens import issue_token


def _picture(image_format: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (4, 3), "orange").save(out, image_format)
    return out.getvalue()


PNG = _picture("PNG")
GOOD = [
    ("image/jpeg", _picture("JPEG")),
    ("image/png", PNG),
    ("image/webp", _picture("WEBP")),
    ("audio/mpeg", b"ID3\x04\x00xx"),
    ("audio/mpeg", b"\xff\xfb\x90\x00"),
    ("audio/ogg", b"OggS\x00xx"),
    ("audio/mp4", b"\x00\x00\x00\x18ftypM4A "),
    ("audio/webm", b"\x1a\x45\xdf\xa3xx"),
]


@pytest.fixture
def client(db_session, tmp_path, monkeypatch):
    storage = LocalDiskMediaStorage(str(tmp_path))
    monkeypatch.setattr(library, "get_media_storage", lambda: storage)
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


def _upload(client, who, data=PNG, content_type="image/png"):
    headers = {**_as(who), "Content-Type": content_type}
    return client.post("/admin/library/media", content=data, headers=headers)


def _fetch(client, who, ref):
    return client.get("/library/media/" + ref.removeprefix("library:"), headers=_as(who))


def _nothing_stored(db_session, tmp_path) -> bool:
    rows = db_session.scalar(select(func.count()).select_from(LibraryFile))
    return rows == 0 and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("content_type", "data"), GOOD)
def test_keeps_a_good_file_under_its_sniffed_type(client, db_session, admin, content_type, data):
    made = _upload(client, admin, data, content_type)
    assert made.status_code == 201, made.text
    ref = made.json()["media_ref"]
    assert made.json()["content_type"] == content_type
    row = db_session.get(LibraryFile, uuid.UUID(ref.removeprefix("library:")))
    assert (row.content_type, row.size_bytes) == (content_type, len(data))
    fetched = _fetch(client, admin, ref)
    assert (fetched.status_code, fetched.content) == (200, data)
    assert fetched.headers["content-type"] == content_type
    assert fetched.headers["x-content-type-options"] == "nosniff"
    assert fetched.headers["cache-control"] == "private"


@pytest.mark.parametrize(
    ("content_type", "data", "status"),
    [
        ("text/plain", b"hello", 415),
        ("image/jpeg", b"%PDF-1.7 renamed to .jpg", 415),
        ("image/jpeg", PNG, 415),
        ("audio/ogg", b"ID3\x04\x00xx", 415),
        ("image/png", b"", 422),
        ("image/png", PNG.ljust(5_000_001, b"x"), 413),
    ],
    ids=["wrong type", "pdf as jpg", "png as jpeg", "mp3 as ogg", "empty", "too big"],
)
def test_refuses_a_bad_upload(client, db_session, tmp_path, admin, content_type, data, status):
    refused = _upload(client, admin, data, content_type)
    assert refused.status_code == status, refused.text
    assert "detail" in refused.json()
    assert _nothing_stored(db_session, tmp_path)


def test_takes_a_file_of_exactly_the_limit(client, admin):
    made = _upload(client, admin, PNG.ljust(5_000_000, b"x"))
    assert made.status_code == 201, made.text


def test_only_an_admin_uploads(client, db_session, tmp_path, elder):
    for who in (elder, _user(db_session, "moderator")):
        assert _upload(client, who).status_code == 403
    headers = {"Content-Type": "image/png"}
    anonymous = client.post("/admin/library/media", content=PNG, headers=headers)
    assert anonymous.status_code == 401
    assert _nothing_stored(db_session, tmp_path)


def test_a_user_fetches_only_while_an_item_using_the_file_is_approved(client, admin, elder):
    ref = _upload(client, admin).json()["media_ref"]
    assert _fetch(client, elder, ref).status_code == 404  # no item uses it
    body = {"kind": "image", "titles": {"en": "T"}, "category": "Daily", "media_ref": ref}
    item_id = client.post("/admin/library", json=body, headers=_as(admin)).json()["item"]["id"]

    def approve(value):
        url = f"/admin/library/{item_id}"
        assert client.patch(url, json={"approved": value}, headers=_as(admin)).status_code == 200

    assert _fetch(client, elder, ref).status_code == 404
    assert _fetch(client, admin, ref).status_code == 200
    approve(True)
    assert _fetch(client, elder, ref).content == PNG
    approve(False)
    assert _fetch(client, elder, ref).status_code == 404


@pytest.mark.parametrize("ref", [str(uuid.uuid4()), "nothing"])
def test_an_unknown_file_is_404(client, admin, elder, ref):
    for who in (admin, elder):
        assert _fetch(client, who, ref).status_code == 404


def test_no_fetch_without_signing_in_and_a_bare_id_is_not_an_admin(client, admin):
    ref = _upload(client, admin).json()["media_ref"]
    url = "/library/media/" + ref.removeprefix("library:")
    assert client.get(url).status_code == 401
    legacy = {"Authorization": f"Bearer {admin.id}"}
    assert client.get(url, headers=legacy).status_code == 404


def test_every_library_route_is_in_the_real_app():
    # From the OpenAPI schema: app.routes does not list what include_router added.
    found = {
        (method, path)
        for path, operations in app.openapi()["paths"].items()
        if "library" in path
        for method in operations
    }
    assert found == {
        ("get", "/admin/library"),
        ("post", "/admin/library"),
        ("patch", "/admin/library/{item_id}"),
        ("post", "/admin/library/media"),
        ("get", "/library/media/{ref}"),
        ("get", "/library/items"),
    }

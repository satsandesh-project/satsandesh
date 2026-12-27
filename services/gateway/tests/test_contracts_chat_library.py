"""contracts/chat/library.py and its mock: the Curated Sharing Library, admin side."""

import json
from pathlib import Path

import pytest
from contracts.chat.common import CONTRACTS_VERSION
from contracts.chat.library import (
    MAX_LIBRARY_MEDIA_BYTES,
    LibraryItemCreate,
    LibraryItemList,
    LibraryItemPatch,
    LibraryItemSaved,
    LibraryMediaOut,
)
from contracts.chat.mock import library as mock_library
from contracts.chat.mock.app import app
from fastapi.testclient import TestClient
from pydantic import ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"
ADMIN = {"X-Mock-Role": "admin"}
ELDER = {"Authorization": "Bearer elder-token"}

IMAGE = {
    "kind": "image",
    "media_ref": "library:abc",
    "titles": {"en": "Om"},
    "category": "Festival",
}
BHAJAN = {
    "kind": "bhajan",
    "karaoke_song_id": "song-1",
    "titles": {"te": "భజన"},
    "category": "Bhajans",
}


@pytest.mark.parametrize(
    "name,model",
    [
        ("library_item_create", LibraryItemCreate),
        ("library_item_patch", LibraryItemPatch),
        ("library_item_saved", LibraryItemSaved),
        ("library_item_list", LibraryItemList),
        ("library_media_out", LibraryMediaOut),
    ],
)
def test_golden_fixture_round_trips(name, model) -> None:
    raw = json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))
    assert model.model_validate(raw).model_dump(mode="json") == raw
    assert raw["contract_version"] == CONTRACTS_VERSION


@pytest.mark.parametrize("body", [IMAGE, {**IMAGE, "kind": "greeting"}, BHAJAN])
def test_each_kind_points_at_its_own_thing(body) -> None:
    assert LibraryItemCreate.model_validate(body).kind.value == body["kind"]


@pytest.mark.parametrize(
    "bad",
    [
        {**IMAGE, "media_ref": None},
        {**IMAGE, "karaoke_song_id": "song-1"},
        {**IMAGE, "kind": "greeting", "media_ref": None},
        {**IMAGE, "kind": "greeting", "karaoke_song_id": "song-1"},
        {**IMAGE, "media_ref": "om.png"},
        {**BHAJAN, "karaoke_song_id": None},
        {**BHAJAN, "karaoke_song_id": ""},
        {**BHAJAN, "media_ref": "library:abc"},
        {**IMAGE, "kind": "video"},
    ],
)
def test_the_wrong_target_for_a_kind_is_refused(bad) -> None:
    with pytest.raises(ValidationError):
        LibraryItemCreate.model_validate(bad)


@pytest.mark.parametrize("titles", [{}, {"en": "   "}, {"en": ""}, {"en": "x" * 121}])
def test_an_item_has_a_title_that_is_not_blank_or_too_long(titles) -> None:
    with pytest.raises(ValidationError):
        LibraryItemCreate.model_validate({**IMAGE, "titles": titles})
    with pytest.raises(ValidationError):
        LibraryItemPatch.model_validate({"titles": titles})


@pytest.mark.parametrize("key", ["", "e", "EN", "en-IN", "telugu", "te ", "te\n", "12"])
def test_a_title_key_that_is_not_a_language_code_is_refused(key) -> None:
    titles = {key: "Om"}
    with pytest.raises(ValidationError):
        LibraryItemCreate.model_validate({**IMAGE, "titles": titles})
    with pytest.raises(ValidationError):
        LibraryItemPatch.model_validate({"titles": titles})


@pytest.mark.parametrize("key", ["te", "hi", "en"])
def test_a_title_key_that_is_a_language_code_is_accepted(key) -> None:
    titles = {key: "Om"}
    assert LibraryItemCreate.model_validate({**IMAGE, "titles": titles}).titles == titles
    assert LibraryItemPatch.model_validate({"titles": titles}).titles == titles


@pytest.fixture
def client():
    mock_library.reset()
    with TestClient(app) as test_client:
        yield test_client


def _add(client, body=IMAGE):
    return client.post("/admin/library", json=body, headers=ADMIN)


def _patch(client, item_id, body, headers=ADMIN):
    return client.patch(f"/admin/library/{item_id}", json=body, headers=headers)


def _upload(client, data=b"png bytes", content_type="image/png", headers=ADMIN):
    return client.post(
        "/admin/library/media",
        content=data,
        headers={**headers, "Content-Type": content_type},
    )


def test_a_new_item_is_unapproved_and_listed_newest_first(client) -> None:
    first = _add(client).json()["item"]
    second = _add(client, BHAJAN).json()["item"]
    assert first["approved"] is False and first["approved_by"] is None
    listed = client.get("/admin/library", headers=ADMIN).json()["items"]
    assert [i["id"] for i in listed] == [second["id"], first["id"]]


def test_approving_records_who_and_withdrawing_clears_it(client) -> None:
    item_id = _add(client).json()["item"]["id"]
    first = {**ADMIN, "X-Mock-User-Id": "asha"}
    other = {**ADMIN, "X-Mock-User-Id": "ravi"}
    assert (
        _patch(client, item_id, {"approved": True}, first).json()["item"]["approved_by"] == "asha"
    )
    again = _patch(client, item_id, {"approved": True}, other).json()["item"]
    assert again["approved_by"] == "asha"
    withdrawn = _patch(client, item_id, {"approved": False}).json()["item"]
    assert withdrawn["approved"] is False and withdrawn["approved_by"] is None


def test_a_patch_changes_only_what_it_sends(client) -> None:
    item = _add(client).json()["item"]
    changed = _patch(client, item["id"], {"category": "Daily"}).json()["item"]
    assert changed["category"] == "Daily"
    assert changed["titles"] == item["titles"] and changed["kind"] == "image"
    assert _patch(client, "nothing", {"approved": True}).status_code == 404


@pytest.mark.parametrize(
    "change",
    [{"kind": "bhajan"}, {"media_ref": "library:other"}, {"karaoke_song_id": "song-2"}],
)
def test_a_patch_naming_what_an_item_points_at_is_refused(client, change) -> None:
    item = _add(client).json()["item"]
    assert _patch(client, item["id"], {"category": "Daily", **change}).status_code == 422
    assert client.get("/admin/library", headers=ADMIN).json()["items"] == [item]


def test_approving_after_a_withdrawal_keeps_the_first_approver(client) -> None:
    item_id = _add(client).json()["item"]["id"]
    first = {**ADMIN, "X-Mock-User-Id": "asha"}
    other = {**ADMIN, "X-Mock-User-Id": "ravi"}
    _patch(client, item_id, {"approved": True}, first)
    _patch(client, item_id, {"approved": False}, other)
    again = _patch(client, item_id, {"approved": True}, other).json()["item"]
    assert again["approved"] is True and again["approved_by"] == "asha"


def test_only_images_and_audio_of_a_sensible_size_are_uploaded(client) -> None:
    assert _upload(client, content_type="audio/mpeg").status_code == 201
    assert _upload(client, content_type="application/pdf").status_code == 415
    assert _upload(client, data=b"").status_code == 422
    assert _upload(client, data=b"x" * (MAX_LIBRARY_MEDIA_BYTES + 1)).status_code == 413


def test_elders_fetch_media_only_once_an_item_using_it_is_approved(client) -> None:
    media_ref = _upload(client).json()["media_ref"]
    url = "/library/media/" + media_ref.removeprefix("library:")
    item_id = _add(client, {**IMAGE, "media_ref": media_ref}).json()["item"]["id"]
    assert client.get(url, headers=ELDER).status_code == 404
    assert client.get(url, headers=ADMIN).status_code == 200
    _patch(client, item_id, {"approved": True})
    for headers in ({}, {"Authorization": "Bearer "}, {"Authorization": "Basic abc"}):
        assert client.get(url, headers=headers).status_code == 401
    fetched = client.get(url, headers=ELDER)
    assert fetched.content == b"png bytes" and fetched.headers["content-type"] == "image/png"


def test_only_an_admin_uses_the_admin_routes(client) -> None:
    moderator = {"X-Mock-Role": "moderator"}
    for headers in ({}, moderator):
        assert client.post("/admin/library", json=IMAGE, headers=headers).status_code == 403
        assert client.get("/admin/library", headers=headers).status_code == 403
        assert _patch(client, "anything", {"approved": True}, headers).status_code == 403
        assert _upload(client, headers=headers).status_code == 403

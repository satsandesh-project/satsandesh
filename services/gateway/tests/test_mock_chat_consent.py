"""The mock of consent and "my data" (contracts/chat/mock/consent.py) follows the contract's rules."""

import io
import uuid
import zipfile

import pytest
from contracts.chat.consent import CONSENT_TEXT_EN, CONSENT_VERSION
from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.mock import app as mock_app
from contracts.chat.mock import consent as mock_consent
from contracts.chat.mydata import (
    ERASED_DISPLAY_NAME,
    EXPORT_ARCHIVE_NAME,
    EXPORT_DATA_FILE,
    MyDataExport,
    recording_name,
)
from fastapi.testclient import TestClient

CIRCLE = str(uuid.uuid4())
ADMIN = {"X-Mock-Role": "admin", "X-Mock-User-Id": "admin-1"}


def _as(user: str, role: str | None = None) -> dict:
    headers = {"X-Mock-User-Id": user}
    if role:
        headers["X-Mock-Role"] = role
    return headers


@pytest.fixture
def client():
    for store in (mock_app._messages, mock_app._message_seq, mock_app._events, mock_app._media):
        store.clear()
    mock_consent.reset()
    mock_admin._actions.clear()
    with TestClient(mock_app.app) as test_client:
        yield test_client


def _send(client, text: str, user: str) -> str:
    body = {
        "client_msg_id": str(uuid.uuid4()),
        "target_type": "circle",
        "target_id": CIRCLE,
        "kind": "text",
        "text": text,
    }
    resp = client.post("/messages", json=body, headers=_as(user))
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _ask(client, user: str, reason: str | None = None, role: str | None = None):
    return client.post("/me/erasure-request", json={"reason": reason}, headers=_as(user, role))


# --- consent -----------------------------------------------------------------------------------


def test_english_has_the_wording_and_no_voice(client) -> None:
    body = client.get("/consent", params={"language": "en"}, headers=_as("a")).json()
    assert body["text"] == CONSENT_TEXT_EN and body["audio_url"] is None
    assert body["version"] == CONSENT_VERSION and body["in_your_language"] is True


@pytest.mark.parametrize("language", ["te", "hi"])
def test_telugu_and_hindi_have_a_voice_that_can_be_fetched(client, language) -> None:
    body = client.get("/consent", params={"language": language}, headers=_as("a")).json()
    assert body["language"] == language and body["in_your_language"] is True
    audio = client.get(body["audio_url"])
    assert audio.status_code == 200 and audio.headers["content-type"].startswith("audio/")


def test_a_language_the_service_cannot_make_is_answered_in_english(client) -> None:
    body = client.get("/consent", params={"language": "ta"}, headers=_as("a")).json()
    assert body["language"] == "en" and body["in_your_language"] is False


def test_nobody_has_agreed_until_they_act(client) -> None:
    status = client.get("/me/consent", headers=_as("a")).json()
    assert status["accepted"] is False and status["current_version"] == CONSENT_VERSION


def test_accepting_records_the_version_the_language_and_the_time(client) -> None:
    body = {"version": CONSENT_VERSION, "language": "te"}
    resp = client.post("/me/consent", json=body, headers=_as("a"))
    assert resp.status_code == 201
    out = resp.json()
    assert out["accepted"] is True and out["accepted_language"] == "te" and out["accepted_at"]
    assert client.get("/me/consent", headers=_as("b")).json()["accepted"] is False  # only theirs


def test_an_old_version_cannot_be_accepted(client) -> None:
    resp = client.post(
        "/me/consent", json={"version": "1999-1", "language": "te"}, headers=_as("a")
    )
    assert resp.status_code == 409
    assert client.get("/me/consent", headers=_as("a")).json()["accepted"] is False


def test_accepting_twice_is_a_retry_not_an_error_and_the_first_stands(client) -> None:
    first = client.post(
        "/me/consent", json={"version": CONSENT_VERSION, "language": "te"}, headers=_as("a")
    ).json()
    again = client.post(
        "/me/consent", json={"version": CONSENT_VERSION, "language": "hi"}, headers=_as("a")
    )
    assert again.status_code == 201
    assert again.json()["accepted_at"] == first["accepted_at"]
    assert again.json()["accepted_language"] == "te"


# --- asking to be erased -----------------------------------------------------------------------


def test_asking_makes_a_pending_request_the_person_can_read_back(client) -> None:
    resp = _ask(client, "lakshmi", "please remove me")
    assert resp.status_code == 201 and resp.json()["status"] == "pending"
    assert (
        client.get("/me/erasure-request", headers=_as("lakshmi")).json()["id"] == resp.json()["id"]
    )


def test_no_reason_is_needed(client) -> None:
    assert _ask(client, "lakshmi").status_code == 201


def test_only_one_request_waits_at_a_time(client) -> None:
    _ask(client, "lakshmi")
    assert _ask(client, "lakshmi").status_code == 409


def test_a_person_who_never_asked_has_nothing_to_read(client) -> None:
    assert client.get("/me/erasure-request", headers=_as("lakshmi")).status_code == 404


def test_a_waiting_request_can_be_withdrawn_and_then_asked_again(client) -> None:
    _ask(client, "lakshmi")
    out = client.delete("/me/erasure-request", headers=_as("lakshmi"))
    assert out.status_code == 200 and out.json()["status"] == "withdrawn"
    assert client.delete("/me/erasure-request", headers=_as("lakshmi")).status_code == 409
    assert _ask(client, "lakshmi").status_code == 201


# --- the admin's side --------------------------------------------------------------------------


def test_only_an_admin_sees_the_queue_and_it_counts_without_reading(client) -> None:
    _send(client, "secret words", "lakshmi")
    _ask(client, "lakshmi")
    assert client.get("/admin/erasure-requests", headers=_as("lakshmi")).status_code == 403
    queue = client.get("/admin/erasure-requests", headers=ADMIN).json()
    assert queue["items"][0]["impact"]["messages"] == 1
    assert "secret words" not in str(queue)


def test_declining_needs_a_note_for_the_person_and_they_can_read_it(client) -> None:
    request_id = _ask(client, "lakshmi").json()["id"]
    url = f"/admin/erasure-requests/{request_id}/decide"
    assert client.post(url, json={"decision": "decline"}, headers=ADMIN).status_code == 422
    resp = client.post(url, json={"decision": "decline", "note": "Call the office"}, headers=ADMIN)
    assert resp.status_code == 200 and resp.json()["report"] is None
    mine = client.get("/me/erasure-request", headers=_as("lakshmi")).json()
    assert mine["status"] == "declined" and mine["decision_note"] == "Call the office"


def test_approving_deletes_the_persons_messages_and_ends_their_account(client) -> None:
    _send(client, "mine", "lakshmi")
    _send(client, "someone elses", "ravi")
    request_id = _ask(client, "lakshmi", "bye").json()["id"]
    resp = client.post(
        f"/admin/erasure-requests/{request_id}/decide", json={"decision": "approve"}, headers=ADMIN
    )
    assert resp.status_code == 200
    out = resp.json()
    assert out["report"]["messages_erased"] == 1
    assert out["request"]["status"] == "completed"
    assert out["request"]["user_display_name"] == ERASED_DISPLAY_NAME
    assert out["request"]["reason"] is None  # their own words go with them
    texts = [m.text for batch in mock_app._messages.values() for m in batch]
    assert texts == ["someone elses"]
    assert client.get("/me/consent", headers=_as("lakshmi")).status_code == 401


def test_an_admin_cannot_decide_their_own_request(client) -> None:
    request_id = _ask(client, "admin-1", role="admin").json()["id"]
    resp = client.post(
        f"/admin/erasure-requests/{request_id}/decide",
        json={"decision": "decline", "note": "x"},
        headers=ADMIN,
    )
    assert resp.status_code == 403


@pytest.mark.parametrize("role", ["admin", "moderator"])
def test_a_person_with_a_role_cannot_be_erased_until_it_is_taken_away(client, role) -> None:
    request_id = _ask(client, "kiran", role=role).json()["id"]
    resp = client.post(
        f"/admin/erasure-requests/{request_id}/decide", json={"decision": "approve"}, headers=ADMIN
    )
    assert resp.status_code == 409
    assert client.get("/me/erasure-request", headers=_as("kiran")).json()["status"] == "pending"


def test_a_decision_is_final(client) -> None:
    request_id = _ask(client, "lakshmi").json()["id"]
    url = f"/admin/erasure-requests/{request_id}/decide"
    client.post(url, json={"decision": "decline", "note": "no"}, headers=ADMIN)
    assert client.post(url, json={"decision": "approve"}, headers=ADMIN).status_code == 409


def test_every_decision_is_in_the_audit_log_without_content(client) -> None:
    _send(client, "private words", "lakshmi")
    request_id = _ask(client, "lakshmi", "a private reason").json()["id"]
    client.post(
        f"/admin/erasure-requests/{request_id}/decide", json={"decision": "approve"}, headers=ADMIN
    )
    assert [a.action.value for a in mock_admin._actions] == ["erasure.approve"]
    logged = str(mock_admin._actions)
    assert "private words" not in logged and "a private reason" not in logged


# --- the export --------------------------------------------------------------------------------


def test_the_export_is_the_persons_own_and_says_what_it_leaves_out(client) -> None:
    _send(client, "my words", "lakshmi")
    _send(client, "ravis words", "ravi")
    client.post(
        "/me/consent", json={"version": CONSENT_VERSION, "language": "te"}, headers=_as("lakshmi")
    )
    out = client.get("/me/export", headers=_as("lakshmi")).json()
    assert [m["text"] for m in out["messages"]] == ["my words"]
    assert out["consent"]["accepted"] is True and len(out["consents"]) == 1
    assert out["notes"] and "ravis words" not in str(out)


def test_the_archive_holds_the_json_and_the_persons_own_recordings(client) -> None:
    def upload(user: str, audio: bytes) -> str:
        made = client.post(
            "/media", params={"format": "webm_opus"}, content=audio, headers=_as(user)
        )
        ref = made.json()
        body = {
            "client_msg_id": str(uuid.uuid4()),
            "target_type": "circle",
            "target_id": str(uuid.uuid4()),
            "kind": "voice",
            "media_ref": ref,
        }
        assert client.post("/messages", json=body, headers=_as(user)).status_code == 200
        return ref["uri"]

    upload("lakshmi", b"her voice")
    upload("ravi", b"his voice")

    resp = client.get("/me/export/archive", headers=_as("lakshmi"))

    assert resp.status_code == 200 and resp.headers["content-type"] == "application/zip"
    assert EXPORT_ARCHIVE_NAME in resp.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
        data = MyDataExport.model_validate_json(archive.read(EXPORT_DATA_FILE))
        (message,) = data.messages
        name = recording_name(message.media_id, "webm_opus")
        assert sorted(archive.namelist()) == sorted([EXPORT_DATA_FILE, name])
        assert archive.read(name) == b"her voice"

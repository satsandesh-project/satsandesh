"""The mock of appeals and the quarantine (contracts/chat/mock/app.py)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from contracts.chat.appeals import QUARANTINE
from contracts.chat.mock import app as mock_app
from fastapi.testclient import TestClient

MOD = {"X-Mock-Role": "moderator", "X-Mock-User-Id": str(uuid.uuid4())}
CIRCLE = str(uuid.uuid4())


def _as(user: str) -> dict:
    return {"X-Mock-User-Id": user}


@pytest.fixture
def client():
    for store in (mock_app._messages, mock_app._message_seq, mock_app._events):
        store.clear()
    mock_app._appeals.clear()
    mock_app._appeal_seq.clear()
    mock_app._quarantine_from.clear()
    with TestClient(mock_app.app) as test_client:
        yield test_client


def _send(client, text: str, user: str = "lakshmi") -> str:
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


def _own(client, message_id: str, user: str = "lakshmi") -> dict:
    batch = client.get(
        "/messages", params={"target_type": "circle", "target_id": CIRCLE}, headers=_as(user)
    ).json()
    return next(m for m in batch["messages"] if m["id"] == message_id)


def test_the_senders_own_blocked_message_carries_the_quarantine_and_no_appeal_yet(client):
    mid = _send(client, "this will block")
    mine = _own(client, mid)

    assert mine["status"] == "blocked" and mine["appeal_status"] is None
    until = datetime.fromisoformat(mine["quarantine_until"])
    assert timedelta(hours=71) < until - datetime.now(UTC) <= QUARANTINE
    seen_by_other = _own(client, mid, "someone-else")
    assert seen_by_other["quarantine_until"] is None and seen_by_other["appeal_status"] is None


def test_a_blocked_sender_appeals_a_moderator_overturns_and_the_sender_is_told(client):
    mid = _send(client, "this will block")

    made = client.post(
        f"/messages/{mid}/appeal", json={"reason": "I meant no harm"}, headers=_as("lakshmi")
    )
    assert made.status_code == 201 and made.json()["status"] == "open"
    assert made.json()["outcome_notice"] is None
    assert _own(client, mid)["appeal_status"] == "open"

    queue = client.get("/moderation/appeals", headers=MOD).json()["items"]
    assert [i["appeal"]["message_id"] for i in queue] == [mid]
    assert queue[0]["message"]["original_text"] == "this will block"

    done = client.post(
        f"/moderation/appeals/{queue[0]['appeal']['id']}/resolve",
        json={"outcome": "overturned", "note": "fine"},
        headers=MOD,
    )
    assert done.status_code == 200
    assert done.json()["message_status"] == "sent"
    assert done.json()["appeal"]["resolved_by"] == MOD["X-Mock-User-Id"]

    told = client.get(f"/messages/{mid}/appeal", headers=_as("lakshmi")).json()
    assert told["status"] == "overturned" and told["outcome_notice"]
    assert "resolved_by" not in told and "resolution_note" not in told
    assert client.get("/moderation/appeals", headers=MOD).json()["items"] == []
    assert _own(client, mid)["quarantine_until"] is None


def test_an_upheld_appeal_leaves_the_message_blocked_and_the_clock_running(client):
    mid = _send(client, "this will block")
    before = _own(client, mid)["quarantine_until"]
    client.post(f"/messages/{mid}/appeal", json={"reason": "please"}, headers=_as("lakshmi"))
    appeal_id = client.get("/moderation/appeals", headers=MOD).json()["items"][0]["appeal"]["id"]

    done = client.post(
        f"/moderation/appeals/{appeal_id}/resolve", json={"outcome": "upheld"}, headers=MOD
    )

    assert done.json()["message_status"] == "blocked"
    assert _own(client, mid)["quarantine_until"] == before
    assert (
        client.get(f"/messages/{mid}/appeal", headers=_as("lakshmi")).json()["status"] == "upheld"
    )


def test_a_held_message_can_be_appealed_too(client):
    mid = _send(client, "please hold this")
    assert (
        client.post(
            f"/messages/{mid}/appeal", json={"reason": "why"}, headers=_as("lakshmi")
        ).status_code
        == 201
    )


def test_one_appeal_per_message_whatever_its_outcome(client):
    mid = _send(client, "this will block")
    body = {"reason": "please"}
    assert (
        client.post(f"/messages/{mid}/appeal", json=body, headers=_as("lakshmi")).status_code == 201
    )
    assert (
        client.post(f"/messages/{mid}/appeal", json=body, headers=_as("lakshmi")).status_code == 409
    )
    appeal_id = client.get("/moderation/appeals", headers=MOD).json()["items"][0]["appeal"]["id"]
    client.post(f"/moderation/appeals/{appeal_id}/resolve", json={"outcome": "upheld"}, headers=MOD)
    assert (
        client.post(f"/messages/{mid}/appeal", json=body, headers=_as("lakshmi")).status_code == 409
    )


def test_an_ordinary_message_cannot_be_appealed(client):
    mid = _send(client, "good morning")
    resp = client.post(f"/messages/{mid}/appeal", json={"reason": "x"}, headers=_as("lakshmi"))
    assert resp.status_code == 409


def test_only_the_author_can_appeal_or_read_it(client):
    mid = _send(client, "this will block")
    other = _as("someone-else")
    assert (
        client.post(f"/messages/{mid}/appeal", json={"reason": "x"}, headers=other).status_code
        == 404
    )
    client.post(f"/messages/{mid}/appeal", json={"reason": "x"}, headers=_as("lakshmi"))
    assert client.get(f"/messages/{mid}/appeal", headers=other).status_code == 404


def test_after_72_hours_an_appeal_is_refused(client):
    mid = _send(client, "this will block")
    mock_app._quarantine_from[mid] = datetime.now(UTC) - timedelta(hours=73)
    resp = client.post(f"/messages/{mid}/appeal", json={"reason": "late"}, headers=_as("lakshmi"))
    assert resp.status_code == 409


def test_resolving_is_for_moderators_and_only_once(client):
    mid = _send(client, "this will block")
    client.post(f"/messages/{mid}/appeal", json={"reason": "x"}, headers=_as("lakshmi"))
    appeal_id = client.get("/moderation/appeals", headers=MOD).json()["items"][0]["appeal"]["id"]
    url = f"/moderation/appeals/{appeal_id}/resolve"

    assert client.post(url, json={"outcome": "upheld"}, headers=_as("lakshmi")).status_code == 403
    assert client.post(url, json={"outcome": "upheld"}, headers=MOD).status_code == 200
    assert client.post(url, json={"outcome": "overturned"}, headers=MOD).status_code == 409
    assert client.get("/moderation/appeals", headers=_as("lakshmi")).status_code == 403
    assert (
        client.post(
            f"/moderation/appeals/{uuid.uuid4()}/resolve", json={"outcome": "upheld"}, headers=MOD
        ).status_code
        == 404
    )


def test_the_trail_shows_who_resolved_it(client):
    mid = _send(client, "this will block")
    client.post(f"/messages/{mid}/appeal", json={"reason": "x"}, headers=_as("lakshmi"))
    appeal_id = client.get("/moderation/appeals", headers=MOD).json()["items"][0]["appeal"]["id"]
    client.post(
        f"/moderation/appeals/{appeal_id}/resolve",
        json={"outcome": "overturned", "note": "ok"},
        headers=MOD,
    )

    events = client.get(f"/moderation/messages/{mid}/events", headers=MOD).json()["events"]

    assert events[-1]["actor_kind"] == "moderator" and events[-1]["action"] == "ALLOW"
    assert events[-1]["note"] == "ok"


def test_nobody_decides_their_own_appeal(client):
    mid = _send(client, "this will block")
    client.post(f"/messages/{mid}/appeal", json={"reason": "please"}, headers=_as("lakshmi"))
    appeal_id = client.get("/moderation/appeals", headers=MOD).json()["items"][0]["appeal"]["id"]
    herself = {"X-Mock-Role": "moderator", "X-Mock-User-Id": "lakshmi"}

    resolve = client.post(
        f"/moderation/appeals/{appeal_id}/resolve",
        json={"outcome": "overturned"},
        headers=herself,
    )
    release = client.post(f"/moderation/messages/{mid}/release", json={}, headers=herself)

    assert resolve.status_code == release.status_code == 403
    assert _own(client, mid)["status"] == "blocked"
    assert _own(client, mid)["appeal_status"] == "open"

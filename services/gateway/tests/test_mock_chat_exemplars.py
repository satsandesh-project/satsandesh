"""The mock of /console/exemplars over the mock moderation queue."""

import uuid

import pytest
from contracts.chat.mock import app as mock_app
from contracts.chat.mock import exemplars as mock_exemplars
from fastapi.testclient import TestClient

MOD = {"X-Mock-Role": "moderator"}


@pytest.fixture
def client():
    mock_app._messages.clear()
    mock_app._message_seq.clear()
    mock_app._events.clear()
    mock_exemplars.reset()
    with TestClient(mock_app.app) as test_client:
        yield test_client


def _held(client) -> str:
    resp = client.post(
        "/messages",
        headers={"X-Mock-User-Id": "mock-user-1"},
        json={
            "client_msg_id": str(uuid.uuid4()),
            "target_type": "user",
            "target_id": str(uuid.uuid4()),
            "kind": "text",
            "text": "hold my ego",
        },
    )
    return resp.json()["id"]


def test_create_list_deactivate_and_rate(client):
    message_id = _held(client)
    created = client.post("/console/exemplars", json={"message_id": message_id}, headers=MOD)
    assert created.status_code == 201, created.text
    client.post(f"/moderation/messages/{message_id}/release", json={}, headers=MOD)

    assert len(client.get("/console/exemplars", headers=MOD).json()["items"]) == 1
    rate = client.get("/console/exemplars/false-hold-rate", headers=MOD).json()
    assert (rate["reviewed"], rate["rate"]) == (1, 1.0)
    off = client.post(f"/console/exemplars/{created.json()['id']}/deactivate", headers=MOD)
    assert off.json()["active"] is False


def test_moderators_only(client):
    assert client.get("/console/exemplars").status_code in (401, 403)

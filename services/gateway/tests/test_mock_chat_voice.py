"""The mock of /voice-command: the three steps, and nothing happens before the second."""

import base64

import pytest
from contracts.chat.mock import app as mock_app
from fastapi.testclient import TestClient

AUDIO = base64.b64encode(b"RIFF").decode()
CONTACTS = [{"id": "c1", "name": "Lakshmi"}, {"id": "c2", "name": "Raju"}]


@pytest.fixture
def client():
    with TestClient(mock_app.app) as test_client:
        yield test_client


def _ask(client, transcript=None, contacts=CONTACTS, **extra):
    body = {"audio_b64": AUDIO, "format": "wav_pcm16", "contacts": contacts, **extra}
    headers = {"X-Mock-Transcript": transcript} if transcript is not None else {}
    return client.post("/voice-command", json=body, headers=headers)


def test_one_name_gets_a_confirmation_to_read_aloud_and_no_action(client):
    out = _ask(client, "send a message to Lakshmi").json()

    assert out["status"] == "confirm" and out["target"]["contact_id"] == "c1"
    assert out["spoken_text"] == "Send a message to Lakshmi?"
    assert out["confirm_token"] and out["expires_at"]


def test_the_default_is_a_message_to_the_first_contact(client):
    assert _ask(client).json()["target"]["name"] == "Lakshmi"


def test_two_of_the_same_name_ask_which_one(client):
    contacts = [{"id": "c1", "name": "Lakshmi"}, {"id": "c3", "name": "Lakshmi Rao"}]
    out = _ask(client, "send a message to Lakshmi", contacts=contacts).json()

    assert out["status"] == "choose" and len(out["choices"]) == 2
    assert out["confirm_token"] is None and out["target"] is None


def test_choosing_one_gives_its_confirmation(client):
    contacts = [{"id": "c1", "name": "Lakshmi"}, {"id": "c3", "name": "Lakshmi Rao"}]
    picked = _ask(client, "send a message to Lakshmi", contacts=contacts).json()["choices"][1]

    out = client.post("/voice-command/choose", json={"choose_token": picked["choose_token"]}).json()

    assert out["status"] == "confirm" and out["target"]["contact_id"] == "c3"


def test_confirming_says_ready_for_that_person(client):
    token = _ask(client, "send a message to Raju").json()["confirm_token"]

    resp = client.post("/voice-command/confirm", json={"confirm_token": token})

    assert resp.status_code == 200
    assert resp.json()["status"] == "ready" and resp.json()["target"]["name"] == "Raju"


def test_a_made_up_or_wrong_kind_of_token_is_refused(client):
    assert (
        client.post("/voice-command/confirm", json={"confirm_token": "x" * 30}).status_code == 410
    )
    choose_token = _ask(
        client,
        "send a message to Lakshmi",
        contacts=[{"id": "a", "name": "Lakshmi"}, {"id": "b", "name": "Lakshmi Rao"}],
    ).json()["choices"][0]["choose_token"]
    assert (
        client.post("/voice-command/confirm", json={"confirm_token": choose_token}).status_code
        == 410
    )


@pytest.mark.parametrize(
    ("transcript", "status"),
    [
        ("send a message to Sita", "no_match"),
        ("what is the weather", "not_understood"),
        ("   ", "try_again"),
    ],
)
def test_the_gentle_answers(client, transcript, status):
    out = _ask(client, transcript).json()

    assert out["status"] == status and out["spoken_text"]
    assert out["confirm_token"] is None and out["target"] is None


def test_a_bad_request_is_a_422(client):
    assert (
        client.post("/voice-command", json={"format": "wav_pcm16", "contacts": []}).status_code
        == 422
    )

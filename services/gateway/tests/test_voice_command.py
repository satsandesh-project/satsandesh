"""POST /voice-command, /choose and /confirm: nothing happens before the person says yes."""

# pytest fixtures imported from test_pipeline look like redefinitions to ruff.

import base64
import time

import pytest
from contracts.ai.language import LanguageCode
from contracts.ai.transcribe import TranscribeResponse
from sqlalchemy import func, select

from app import voice_command
from app.ai_client import AiCallError, AiErrorKind, AiStage
from app.db.models import Message
from tests.test_pipeline import _user

AUDIO = base64.b64encode(b"RIFF....WAVEfmt ").decode()
CONTACTS = [
    {"id": "c-lakshmi", "name": "Lakshmi"},
    {"id": "c-raju", "name": "Raju"},
    {"id": "c-sita", "name": "Aunt Sita"},
]


class FakeAsr:
    """Stands in for the speech service: says what the test set, records what it was asked."""

    def __init__(self):
        self.text = "Send a message to Lakshmi"
        self.error = None
        self.requests = []
        self.stored = {}
        self.deleted = []

    def client(self):
        outer = self

        class Client:
            def transcribe(self, request):
                outer.requests.append(request)
                if outer.error:
                    raise outer.error
                return TranscribeResponse(
                    text=outer.text,
                    detected_language=request.language_hint or LanguageCode.ENGLISH,
                    model_version="fake",
                    duration_ms=1.0,
                )

            def close(self):
                pass

        return Client()


@pytest.fixture
def asr(monkeypatch):
    fake = FakeAsr()
    monkeypatch.setattr(
        voice_command.AiClient, "from_settings", classmethod(lambda cls, settings: fake.client())
    )

    class Storage:
        def put(self, media_id, data):
            fake.stored[media_id] = data

        def delete(self, media_id):
            fake.deleted.append(media_id)

    monkeypatch.setattr(voice_command, "get_media_storage", lambda: Storage())
    voice_command._recent.clear()
    return fake


@pytest.fixture
def elder(db_session, login_as):
    user = _user(db_session, "Elder", language="te")
    db_session.commit()
    login_as(user)
    return user


def _ask(client, contacts=CONTACTS, **extra):
    body = {"audio_b64": AUDIO, "format": "wav_pcm16", "contacts": contacts, **extra}
    return client.post("/voice-command", json=body)


def _messages(db_session) -> int:
    return db_session.scalar(select(func.count()).select_from(Message))


# --- the three steps ---------------------------------------------------------------------------
def test_a_command_gets_a_sentence_to_read_aloud_and_nothing_is_sent(
    client, asr, elder, db_session
):
    out = _ask(client).json()

    assert out["status"] == "confirm" and out["target"] == {
        "contact_id": "c-lakshmi",
        "name": "Lakshmi",
        "contract_version": out["target"]["contract_version"],
    }
    assert out["transcript"] == "Send a message to Lakshmi"
    assert out["confirm_token"] and out["expires_at"]
    assert _messages(db_session) == 0


def test_confirming_says_ready_and_still_sends_nothing(client, asr, elder, db_session):
    token = _ask(client).json()["confirm_token"]

    resp = client.post("/voice-command/confirm", json={"confirm_token": token})

    assert resp.status_code == 200
    assert resp.json()["status"] == "ready" and resp.json()["target"]["contact_id"] == "c-lakshmi"
    assert _messages(db_session) == 0


def test_without_a_confirm_token_there_is_no_way_to_get_ready(client, asr, elder):
    assert (
        client.post("/voice-command/confirm", json={"confirm_token": "x" * 30}).status_code == 410
    )
    assert client.post("/voice-command/confirm", json={}).status_code == 422


def test_two_people_of_a_name_ask_which_and_choosing_leads_to_a_confirmation(client, asr, elder):
    contacts = [{"id": "a", "name": "Lakshmi Devi"}, {"id": "b", "name": "Lakshmi Rao"}]
    out = _ask(client, contacts=contacts).json()

    assert out["status"] == "choose" and [c["contact_id"] for c in out["choices"]] == ["a", "b"]
    assert out["confirm_token"] is None and "Lakshmi Devi" in out["spoken_text"]

    picked = client.post(
        "/voice-command/choose", json={"choose_token": out["choices"][1]["choose_token"]}
    ).json()

    assert picked["status"] == "confirm" and picked["target"]["name"] == "Lakshmi Rao"
    ready = client.post("/voice-command/confirm", json={"confirm_token": picked["confirm_token"]})
    assert ready.json()["target"]["contact_id"] == "b"


def test_a_choose_token_cannot_stand_in_for_a_confirm_token(client, asr, elder):
    contacts = [{"id": "a", "name": "Lakshmi Devi"}, {"id": "b", "name": "Lakshmi Rao"}]
    token = _ask(client, contacts=contacts).json()["choices"][0]["choose_token"]

    assert client.post("/voice-command/confirm", json={"confirm_token": token}).status_code == 410


# --- what is understood, in each language -------------------------------------------------------
@pytest.mark.parametrize(
    ("language", "said"),
    [
        ("en", "please send a message to Lakshmi"),
        ("hi", "लक्ष्मी को संदेश भेजो"),
        ("te", "లక్ష్మికి సందేశం పంపండి"),
        ("te", "Laxmi ki message pampu"),
    ],
)
def test_the_command_is_understood_in_each_language(client, asr, elder, language, said):
    asr.text = said

    out = _ask(client, language=language).json()

    assert out["status"] == "confirm" and out["target"]["contact_id"] == "c-lakshmi"
    assert out["language"] == language


def test_a_name_saved_in_telugu_is_found_by_the_spoken_latin_name(client, asr, elder):
    asr.text = "send a message to Lakshmi"

    out = _ask(client, contacts=[{"id": "t", "name": "లక్ష్మి"}]).json()

    assert out["status"] == "confirm" and out["target"]["contact_id"] == "t"


@pytest.mark.parametrize(
    ("language", "fragment"),
    [("en", "Send a message to Lakshmi?"), ("hi", "लक्ष्मी को संदेश भेजें?"), ("te", "లక్ష్మి కి సందేశం")],
)
def test_the_sentence_is_in_the_persons_language(client, asr, elder, language, fragment):
    contacts = [{"id": "c", "name": "लक्ष्मी" if language == "hi" else "Lakshmi"}]
    if language == "te":
        contacts[0]["name"] = "లక్ష్మి"

    assert fragment in _ask(client, contacts=contacts, language=language).json()["spoken_text"]


def test_the_language_defaults_to_the_persons_saved_one(client, asr, elder):
    out = _ask(client).json()

    assert out["language"] == "te"
    assert asr.requests[0].language_hint == LanguageCode.TELUGU


def test_the_speech_service_is_told_which_language_to_expect(client, asr, elder):
    _ask(client, language="hi")

    assert asr.requests[0].language_hint == LanguageCode.HINDI


# --- the gentle answers --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("said", "status"),
    [
        ("send a message to Sunita", "no_match"),
        ("what is the weather", "not_understood"),
        ("send a message", "not_understood"),
        ("", "try_again"),
        ("   ", "try_again"),
    ],
)
def test_an_answer_that_is_not_a_confirmation_has_nothing_to_act_on(
    client, asr, elder, said, status
):
    asr.text = said

    out = _ask(client).json()

    assert out["status"] == status and out["spoken_text"]
    assert out["target"] is None and out["confirm_token"] is None and out["choices"] == []


@pytest.mark.parametrize("language", ["en", "hi", "te"])
def test_every_gentle_sentence_exists_in_every_language(language):
    for kind in ("no_match", "not_understood", "try_again", "choose", "confirm", "ready"):
        assert voice_command.spoken(kind, language, name="X", names="X, Y").strip()


def test_a_speech_service_failure_is_a_spoken_retry_not_an_error(client, asr, elder):
    asr.error = AiCallError(AiStage.TRANSCRIBE, AiErrorKind.UNREACHABLE, "down", retryable=True)

    resp = _ask(client)

    assert resp.status_code == 200 and resp.json()["status"] == "try_again"


# --- the recording ------------------------------------------------------------------------------
def test_the_recording_is_deleted_after_use_even_when_listening_fails(client, asr, elder):
    _ask(client)
    asr.error = AiCallError(AiStage.TRANSCRIBE, AiErrorKind.UNREACHABLE, "down", retryable=True)
    _ask(client)

    assert len(asr.stored) == 2 and sorted(asr.deleted) == sorted(asr.stored)


def test_a_bad_recording_never_reaches_the_speech_service(client, asr, elder):
    assert _ask(client, audio_b64="!!not base64!!").status_code == 422
    assert (
        _ask(client, audio_b64=base64.b64encode(b"x" * (1024 * 1024 + 1)).decode()).status_code
        == 422
    )
    assert asr.requests == [] and asr.stored == {}


# --- tokens -------------------------------------------------------------------------------------
def test_a_token_changed_by_one_character_is_refused(client, asr, elder):
    token = _ask(client).json()["confirm_token"]
    body, signature = token.split(".")
    forged = body[:-1] + ("A" if body[-1] != "A" else "B") + "." + signature

    assert client.post("/voice-command/confirm", json={"confirm_token": forged}).status_code == 410
    assert client.post("/voice-command/confirm", json={"confirm_token": token}).status_code == 200


def test_a_token_for_another_person_is_refused(client, asr, elder, db_session, login_as):
    token = _ask(client).json()["confirm_token"]
    login_as(_user(db_session, "Someone else", language="en"))

    assert client.post("/voice-command/confirm", json={"confirm_token": token}).status_code == 410


def test_a_token_expires(client, asr, elder, monkeypatch):
    token = _ask(client).json()["confirm_token"]
    later = time.time() + voice_command.TOKEN_TTL_SECONDS + 5
    monkeypatch.setattr(voice_command.time, "time", lambda: later)

    assert client.post("/voice-command/confirm", json={"confirm_token": token}).status_code == 410


# --- limits -------------------------------------------------------------------------------------
def test_asking_too_often_waits(client, asr, elder, monkeypatch):
    monkeypatch.setattr(voice_command, "RATE_LIMIT_CALLS", 2)

    assert [_ask(client).status_code for _ in range(3)] == [200, 200, 429]


def test_a_request_with_no_contacts_finds_nobody(client, asr, elder):
    assert _ask(client, contacts=[]).json()["status"] == "no_match"


def test_too_many_contacts_are_refused(client, asr, elder):
    many = [{"id": str(i), "name": f"N{i}"} for i in range(201)]

    assert _ask(client, contacts=many).status_code == 422

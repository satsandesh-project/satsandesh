"""contracts/chat/voice.py: the shape of each answer, and the limits on what comes in."""

import base64
from datetime import UTC, datetime

import pytest
from contracts.chat import voice
from pydantic import ValidationError

TOKEN = "q7Hn3vLx9Tz2WmRc5Ypd8KaE"
NOW = datetime(2026, 12, 19, 9, 2, tzinfo=UTC)
LAKSHMI = voice.VoicePerson(contact_id="c1", name="Lakshmi")


def _out(**fields):
    base = {"language": "en", "spoken_text": "Hello."}
    return voice.VoiceCommandOut(**{**base, **fields})


def test_a_confirm_answer_has_a_person_and_a_token():
    out = _out(
        status="confirm", intent="send_message", target=LAKSHMI, confirm_token=TOKEN, expires_at=NOW
    )
    assert out.target.name == "Lakshmi"


@pytest.mark.parametrize("missing", ["intent", "target", "confirm_token", "expires_at"])
def test_a_confirm_answer_missing_any_part_is_refused(missing):
    fields = {
        "status": "confirm",
        "intent": "send_message",
        "target": LAKSHMI,
        "confirm_token": TOKEN,
        "expires_at": NOW,
    }
    del fields[missing]
    with pytest.raises(ValidationError):
        _out(**fields)


def test_a_choose_answer_needs_two_to_five_people_and_no_target():
    choices = [
        voice.VoiceChoice(contact_id=f"c{i}", name=f"Lakshmi {i}", choose_token=TOKEN + str(i))
        for i in range(2)
    ]
    assert _out(status="choose", choices=choices, expires_at=NOW).choices
    with pytest.raises(ValidationError):
        _out(status="choose", choices=choices[:1], expires_at=NOW)
    with pytest.raises(ValidationError):
        _out(status="choose", choices=choices, expires_at=NOW, target=LAKSHMI)
    with pytest.raises(ValidationError):
        _out(status="choose", choices=choices * 3, expires_at=NOW)


@pytest.mark.parametrize("status", ["no_match", "not_understood", "try_again"])
def test_a_reprompt_carries_no_person_choice_or_token(status):
    assert _out(status=status).confirm_token is None
    for extra in ({"target": LAKSHMI}, {"confirm_token": TOKEN}):
        with pytest.raises(ValidationError):
            _out(status=status, **extra)


def test_the_spoken_sentence_is_never_empty():
    with pytest.raises(ValidationError):
        _out(status="try_again", spoken_text="")


def test_only_english_hindi_and_telugu_are_understood():
    for language in ("te", "hi", "en"):
        assert _out(status="try_again", language=language)
    for language in ("ta", "kn", "fr"):
        with pytest.raises(ValidationError):
            _out(status="try_again", language=language)


def _request(**fields):
    base = {
        "audio_b64": base64.b64encode(b"RIFF").decode(),
        "format": "wav_pcm16",
        "contacts": [{"id": "c1", "name": "Lakshmi"}],
    }
    return voice.VoiceCommandIn(**{**base, **fields})


def test_a_request_takes_a_recording_and_the_persons_contacts():
    assert _request(language="te", duration_ms=2000).contacts[0].name == "Lakshmi"


def test_the_request_limits():
    with pytest.raises(ValidationError):
        _request(audio_b64="")
    with pytest.raises(ValidationError):
        _request(audio_b64="A" * (voice.MAX_AUDIO_B64_CHARS + 1))
    with pytest.raises(ValidationError):
        _request(format="mp3")
    with pytest.raises(ValidationError):
        _request(contacts=[{"id": "c", "name": "x"}] * (voice.MAX_CONTACTS + 1))
    with pytest.raises(ValidationError):
        _request(contacts=[{"id": "c", "name": ""}])
    with pytest.raises(ValidationError):
        _request(contacts=[{"id": "c", "name": "x", "phone": "1"}])  # nothing extra travels


def test_tokens_have_a_sane_size():
    with pytest.raises(ValidationError):
        voice.VoiceConfirmIn(confirm_token="short")
    with pytest.raises(ValidationError):
        voice.VoiceChooseIn(choose_token="x" * 1001)

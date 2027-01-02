"""Consent (contracts/chat/consent.py): the saved wording and its voice, and accepting it.

Written to the rules: Telugu and Hindi are made ONCE by the translation and speech service, text and
voice together, then saved and never changed; nothing is saved unless both came back; English has
no voice; accepting names the current version, a retry is not an error and the first agreement
stands.
"""

import uuid

import pytest
from contracts.ai.common import AudioFormat, AudioRef, DegradedMode, DegradedReason
from contracts.ai.render import RenderResponse, RenderResult
from contracts.chat.consent import (
    CONSENT_TEXT_EN,
    CONSENT_VERSION,
    ConsentStatusOut,
    ConsentTextOut,
)
from sqlalchemy import func, select

import app.consent as consent_module
from app.ai_client import AiCallError, AiErrorKind, AiStage
from app.config import get_settings
from app.db.models import Consent, ConsentText
from app.db.models import User as DbUser
from app.media_storage import get_media_storage
from app.tokens import issue_token


def _user(db_session, name="Lakshmi", language="te"):
    user = DbUser(name=name, preferred_language=language, role="elder")
    db_session.add(user)
    db_session.commit()
    return user


def _as(user):
    return {"Authorization": f"Bearer {issue_token(user.id)}"}


@pytest.fixture(autouse=True)
def render(monkeypatch, tmp_path):
    """A stand-in render service that really writes audio files. `fail` makes it unreachable,
    `silent` answers with text and no voice, `on_call` runs while "the service" is busy."""
    monkeypatch.setattr(get_settings(), "AI_RENDER_AUDIO_ROOT", str(tmp_path))
    consent_module._render_failed_at.clear()
    state = {"count": 0, "fail": False, "silent": False, "on_call": None, "files": []}

    class Fake:
        def render(self, request):
            state["count"] += 1
            if state["on_call"] is not None:
                state["on_call"]()
            if state["fail"]:
                raise AiCallError(AiStage.RENDER, AiErrorKind.UNREACHABLE, "down", retryable=True)
            results = []
            for language in request.target_languages:
                name = f"{uuid.uuid4().hex}.wav"
                if state["silent"]:
                    audio = AudioRef(uri="", format=AudioFormat.WAV_PCM16, duration_ms=0)
                    degraded = DegradedMode(active=True, reason=DegradedReason.TEXT_ONLY)
                else:
                    (tmp_path / name).write_bytes(b"RIFF" + name.encode())
                    state["files"].append(name)
                    audio = AudioRef(uri=f"file:///x/{name}", format=AudioFormat.WAV_PCM16)
                    degraded = DegradedMode(active=False, reason=DegradedReason.NONE)
                results.append(
                    RenderResult(
                        language=language,
                        text=f"[{language.value}] {request.pivot_text}",
                        audio=audio,
                        model_version_translate="t",
                        model_version_tts="v",
                        duration_ms=10,
                        degraded=degraded,
                    )
                )
            return RenderResponse(results=results)

        def close(self):
            pass

    monkeypatch.setattr(consent_module, "_ai_client", lambda: Fake())
    return state


# --- the wording -------------------------------------------------------------------------------


def test_english_is_the_contracts_text_with_no_voice_and_no_service_call(
    client, db_session, render
):
    person = _user(db_session)
    resp = client.get("/consent", params={"language": "en"}, headers=_as(person))
    out = ConsentTextOut.model_validate(resp.json())
    assert out.text == CONSENT_TEXT_EN and out.audio_url is None and out.in_your_language
    assert out.version == CONSENT_VERSION
    assert render["count"] == 0


def test_telugu_is_made_once_text_and_voice_together_and_then_saved(client, db_session, render):
    person = _user(db_session)
    first = client.get("/consent", params={"language": "te"}, headers=_as(person)).json()
    again = client.get("/consent", params={"language": "te"}, headers=_as(person)).json()

    assert render["count"] == 1  # the service was asked once, however many people ask
    assert first == again
    out = ConsentTextOut.model_validate(first)
    assert out.language == "te" and out.in_your_language and not out.degraded
    assert out.text == f"[te] {CONSENT_TEXT_EN}"
    assert out.audio_url == "/consent/audio/te"
    saved = db_session.get(ConsentText, (CONSENT_VERSION, "te"))
    assert saved.text == out.text and saved.audio_key
    assert get_media_storage().get(saved.audio_key)


def test_the_voice_is_served_to_a_signed_in_person_and_only_to_them(client, db_session):
    person = _user(db_session)
    client.get("/consent", params={"language": "hi"}, headers=_as(person))
    voice = client.get("/consent/audio/hi", headers=_as(person))
    assert voice.status_code == 200 and voice.headers["content-type"].startswith("audio/")
    assert voice.content
    assert client.get("/consent/audio/hi").status_code == 401


def test_there_is_no_voice_to_fetch_for_english_or_before_it_is_made(client, db_session):
    person = _user(db_session)
    assert client.get("/consent/audio/en", headers=_as(person)).status_code == 404
    assert client.get("/consent/audio/te", headers=_as(person)).status_code == 404


def test_a_language_the_service_cannot_make_is_answered_in_english(client, db_session, render):
    person = _user(db_session)
    out = client.get("/consent", params={"language": "ta"}, headers=_as(person)).json()
    assert out["language"] == "en" and out["in_your_language"] is False
    assert render["count"] == 0


def test_a_regional_language_tag_means_its_main_language(client, db_session):
    person = _user(db_session)
    out = client.get("/consent", params={"language": "te-IN"}, headers=_as(person)).json()
    assert out["language"] == "te" and out["in_your_language"] is True


def test_when_the_service_is_down_the_person_gets_our_own_text_and_nothing_is_saved(
    client, db_session, render
):
    person = _user(db_session)
    render["fail"] = True
    out = ConsentTextOut.model_validate(
        client.get("/consent", params={"language": "te"}, headers=_as(person)).json()
    )
    assert out.degraded and out.audio_url is None
    assert out.text == consent_module.FALLBACK_TEXT["te"]
    assert db_session.scalar(select(func.count()).select_from(ConsentText)) == 0


def test_a_text_with_no_voice_is_not_saved_either(client, db_session, render):
    """A saved half result would be fixed for good, and the voice is the point."""
    person = _user(db_session)
    render["silent"] = True
    out = client.get("/consent", params={"language": "te"}, headers=_as(person)).json()
    assert out["degraded"] is True and out["audio_url"] is None
    assert db_session.scalar(select(func.count()).select_from(ConsentText)) == 0


def test_a_down_service_is_not_asked_again_at_once_but_is_asked_again_later(
    client, db_session, render
):
    person = _user(db_session)
    render["fail"] = True
    client.get("/consent", params={"language": "te"}, headers=_as(person))
    client.get("/consent", params={"language": "te"}, headers=_as(person))
    assert render["count"] == 1  # the cool-down: one slow call, not one per person

    consent_module._render_failed_at.clear()  # the pause is over
    render["fail"] = False
    out = client.get("/consent", params={"language": "te"}, headers=_as(person)).json()
    assert render["count"] == 2 and out["degraded"] is False and out["audio_url"]


def test_the_fallback_is_real_telugu_and_hindi_and_the_service_text_is_not_it():
    assert "సత్సందేశానికి" in consent_module.FALLBACK_TEXT["te"]
    assert "सत्संदेश" in consent_module.FALLBACK_TEXT["hi"]
    assert set(consent_module.FALLBACK_TEXT) == set(consent_module.VOICED)


def test_a_render_that_loses_the_race_keeps_the_winners_text_and_voice(
    client, db_session, render, tmp_path
):
    """Two people ask at once; the other request saved first. Its text and ITS voice stand, and the
    loser's file is deleted, so the saved text and voice can never be from two different runs."""
    person = _user(db_session)
    winner_key = "consent-test-winner"
    get_media_storage().put(winner_key, b"winners voice")

    def other_request_saves_first():
        from app.db.base import SessionLocal

        with SessionLocal() as other:
            other.add(
                ConsentText(
                    version=CONSENT_VERSION,
                    language="te",
                    text="the winners text",
                    audio_key=winner_key,
                    audio_format="webm_opus",
                )
            )
            other.commit()

    before = {p.name for p in _media_root().glob("consent-*")}
    render["on_call"] = other_request_saves_first
    out = client.get("/consent", params={"language": "te"}, headers=_as(person)).json()

    assert out["text"] == "the winners text"
    assert client.get("/consent/audio/te", headers=_as(person)).content == b"winners voice"
    after = {p.name for p in _media_root().glob("consent-*")}
    assert after - before == set()  # the loser's file is gone, nothing new was left behind


def _media_root():
    from pathlib import Path

    return Path(get_settings().MEDIA_STORAGE_ROOT)


# --- accepting ---------------------------------------------------------------------------------


def test_nobody_has_agreed_until_they_act(client, db_session):
    person = _user(db_session)
    out = ConsentStatusOut.model_validate(client.get("/me/consent", headers=_as(person)).json())
    assert out.accepted is False and out.current_version == CONSENT_VERSION


def test_accepting_records_version_language_and_time_for_that_person_only(client, db_session):
    person, other = _user(db_session), _user(db_session, "Ravi")
    resp = client.post(
        "/me/consent", json={"version": CONSENT_VERSION, "language": "te"}, headers=_as(person)
    )
    assert resp.status_code == 201
    out = ConsentStatusOut.model_validate(resp.json())
    assert out.accepted and out.accepted_language == "te" and out.accepted_at
    row = db_session.scalar(select(Consent).where(Consent.user_id == person.id))
    assert row.version == CONSENT_VERSION and row.language == "te"
    assert client.get("/me/consent", headers=_as(other)).json()["accepted"] is False


def test_an_old_version_cannot_be_accepted(client, db_session):
    person = _user(db_session)
    resp = client.post(
        "/me/consent", json={"version": "1999-1", "language": "te"}, headers=_as(person)
    )
    assert resp.status_code == 409
    assert db_session.scalar(select(func.count()).select_from(Consent)) == 0


def test_accepting_twice_is_a_retry_and_the_first_agreement_stands(client, db_session):
    person = _user(db_session)
    first = client.post(
        "/me/consent", json={"version": CONSENT_VERSION, "language": "te"}, headers=_as(person)
    ).json()
    again = client.post(
        "/me/consent", json={"version": CONSENT_VERSION, "language": "hi"}, headers=_as(person)
    )
    assert again.status_code == 201
    assert again.json()["accepted_at"] == first["accepted_at"]
    assert again.json()["accepted_language"] == "te"
    assert db_session.scalar(select(func.count()).select_from(Consent)) == 1


def test_an_agreement_to_an_older_version_does_not_count_as_agreeing_now(client, db_session):
    person = _user(db_session)
    db_session.add(Consent(user_id=person.id, version="2026-01-old", language="te"))
    db_session.commit()
    assert client.get("/me/consent", headers=_as(person)).json()["accepted"] is False


def test_consent_needs_a_sign_in(client):
    assert client.get("/consent").status_code == 401
    assert client.get("/me/consent").status_code == 401
    body = {"version": CONSENT_VERSION, "language": "te"}
    assert client.post("/me/consent", json=body).status_code == 401

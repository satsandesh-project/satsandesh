"""The `event_render` job (app/events_render.py) and the audio's retention, against a real database.

A stand-in render service really writes audio files. What must hold: one call for Telugu and Hindi,
no transaction held while it runs, a result for an old sentence thrown away, whatever came back kept
and the rest retried, the event surviving a render service that is down, and an upcoming event's
audio surviving the 30-day sweep.
"""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from contracts.ai.common import AudioFormat, AudioRef, DegradedMode, DegradedReason
from contracts.ai.render import RenderResponse, RenderResult
from contracts.chat.events import IST
from sqlalchemy import select

from app import events_render
from app.ai_client import AiCallError, AiErrorKind, AiStage
from app.config import get_settings
from app.db import events as store
from app.db.events import Event
from app.db.models import Job, MediaObject
from app.db.models import User as DbUser
from app.media_storage import get_media_storage
from app.retention import sweep_expired_media

SENTENCE = "Tomorrow is Sankranti. Please join the prayer at six in the evening."


@pytest.fixture
def admin(db_session):
    user = DbUser(name="Admin", preferred_language="en", role="admin")
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture
def render(monkeypatch, tmp_path, db_session):
    """`fail`: the service is unreachable. `silent`: languages that come back as text only.
    `during`: called while the render is "running"."""
    monkeypatch.setattr(get_settings(), "AI_RENDER_AUDIO_ROOT", str(tmp_path))
    state = {"calls": [], "fail": False, "silent": set(), "during": None, "in_transaction": None}

    class Fake:
        def render(self, request):
            languages = [language.value for language in request.target_languages]
            state["calls"].append((request.pivot_text, languages))
            state["in_transaction"] = db_session.in_transaction()
            if state["during"]:
                state["during"]()
            if state["fail"]:
                raise AiCallError(AiStage.RENDER, AiErrorKind.UNREACHABLE, "down", retryable=True)
            results = []
            for language in request.target_languages:
                silent = language.value in state["silent"]
                name = f"{uuid.uuid4().hex}.wav"
                (tmp_path / name).write_bytes(name.encode())
                results.append(
                    RenderResult(
                        language=language,
                        text=f"[{language.value}] {request.pivot_text}",
                        audio=AudioRef(uri=f"file:///x/{name}", format=AudioFormat.WAV_PCM16),
                        model_version_translate="t",
                        model_version_tts="v",
                        duration_ms=10,
                        degraded=DegradedMode(
                            active=silent,
                            reason=DegradedReason.TTS_SKIPPED if silent else DegradedReason.NONE,
                        ),
                    )
                )
            return RenderResponse(results=results)

        def close(self):
            pass

    monkeypatch.setattr(events_render, "_ai_client", lambda: Fake())
    return state


def _make(db, admin, day=None, **over):
    fields = {
        "created_by": admin.id,
        "date": day or datetime.now(IST).date() + timedelta(days=7),
        "start_time": None,
        "titles": {"en": "Sankranti"},
        "place": None,
        "circle_id": None,
        "reminder_text": SENTENCE,
    }
    event = store.create_event(db, **{**fields, **over})
    db.commit()
    return event


def _run(db, event, version=None):
    payload = {"event_id": str(event.id), "text_version": version or event.text_version}
    events_render.handle_event_render(db, payload)
    db.commit()


def test_one_call_for_telugu_and_hindi_outside_any_transaction(db_session, admin, render):
    event = _make(db_session, admin)
    _run(db_session, event)
    assert render["calls"] == [(SENTENCE, ["te", "hi"])]
    assert render["in_transaction"] is False, "Postgres kills a transaction left idle"
    rows = store.texts(db_session, event.id)
    assert rows["te"].text == f"[te] {SENTENCE}" and rows["te"].degraded_reason is None
    assert rows["hi"].audio_media_object_id is not None
    media = db_session.get(MediaObject, rows["te"].audio_media_object_id)
    assert media.author_id == admin.id and get_media_storage().get(str(media.id))
    assert rows["en"].audio_media_object_id is None
    assert store.missing_audio(db_session, event.id) == []


def test_running_it_again_asks_for_nothing(db_session, admin, render):
    event = _make(db_session, admin)
    _run(db_session, event)
    _run(db_session, event)
    assert len(render["calls"]) == 1


def test_what_came_back_is_kept_and_the_rest_is_retried(db_session, admin, render):
    event = _make(db_session, admin)
    render["silent"] = {"hi"}
    with pytest.raises(RuntimeError, match="hi"):
        _run(db_session, event)
    db_session.rollback()
    rows = store.texts(db_session, event.id)
    assert rows["te"].audio_media_object_id is not None
    assert rows["hi"].text and rows["hi"].audio_media_object_id is None
    assert rows["hi"].degraded_reason == "tts_skipped"
    render["silent"] = set()
    _run(db_session, event)
    assert render["calls"][-1][1] == ["hi"], "only what is still missing"


def test_a_render_service_that_is_down_leaves_the_event(db_session, admin, render):
    event = _make(db_session, admin)
    render["fail"] = True
    with pytest.raises(RuntimeError):
        _run(db_session, event)
    db_session.rollback()
    assert db_session.get(Event, event.id) is not None
    assert store.missing_audio(db_session, event.id) == ["te", "hi"]


def test_a_sentence_edited_while_rendering_gets_no_old_audio(db_session, engine, admin, render):
    from sqlalchemy.orm import Session

    event = _make(db_session, admin)
    event_id = event.id

    def edit():
        with Session(engine) as other:
            row = store.get_event(other, event_id, lock=True)
            store.update_event(other, row, {"reminder_text": "Come at seven."})
            other.commit()

    render["during"] = edit
    _run(db_session, event, version=1)
    db_session.expire_all()
    rows = store.texts(db_session, event_id)
    assert rows["en"].text == "Come at seven."
    assert rows["te"].text is None and rows["te"].audio_media_object_id is None
    assert db_session.scalars(select(MediaObject)).all() == []


def test_a_job_for_an_old_sentence_or_a_missing_event_does_nothing(db_session, admin, render):
    event = _make(db_session, admin)
    store.update_event(db_session, event, {"reminder_text": "Come at seven."})
    db_session.commit()
    _run(db_session, event, version=1)
    events_render.handle_event_render(
        db_session, {"event_id": str(uuid.uuid4()), "text_version": 1}
    )
    assert render["calls"] == []


def test_the_job_carries_the_text_version(db_session, admin):
    event = _make(db_session, admin)
    events_render.enqueue_render(db_session, event)
    db_session.commit()
    job = db_session.scalars(select(Job)).one()
    assert job.job_type == "event_render"
    assert job.payload == {"event_id": str(event.id), "text_version": 1}


def test_the_job_type_has_its_handler_registered():
    from app import jobs
    from app.main import app  # noqa: F401 - importing it registers the handlers

    assert jobs._HANDLERS[events_render.RENDER_JOB] is events_render.handle_event_render


# --- retention ------------------------------------------------------------------------------------


def _old_audio(db, admin, day, status="draft"):
    """An event on `day` whose Telugu audio is 60 days old."""
    event = _make(db, admin, day=day, reminder_due_at=None)
    media = MediaObject(
        id=uuid.uuid4(),
        author_id=admin.id,
        format="wav_pcm16",
        sha256_hex=uuid.uuid4().hex,
        size_bytes=4,
        duration_ms=10,
        created_at=datetime.now(UTC) - timedelta(days=60),
    )
    db.add(media)
    db.flush()
    get_media_storage().put(str(media.id), b"riff")
    store.texts(db, event.id)["te"].audio_media_object_id = media.id
    event.status = status
    db.commit()
    return media.id


def _today_ist() -> date:
    return datetime.now(IST).date()


@pytest.mark.parametrize("status", ["draft", "published"])
def test_old_audio_for_an_event_still_to_come_survives(db_session, admin, status):
    next_week = _old_audio(db_session, admin, _today_ist() + timedelta(days=7), status)
    today = _old_audio(db_session, admin, _today_ist(), status)
    swept = sweep_expired_media(retention_days=30)
    assert str(next_week) not in swept and str(today) not in swept
    assert get_media_storage().get(str(next_week)) == b"riff"


@pytest.mark.parametrize(("days", "status"), [(-7, "published"), (-1, "draft"), (7, "cancelled")])
def test_after_the_event_or_once_cancelled_the_audio_is_swept(db_session, admin, days, status):
    media_id = _old_audio(db_session, admin, _today_ist() + timedelta(days=days), status)
    swept = sweep_expired_media(retention_days=30)
    assert str(media_id) in swept
    assert get_media_storage().get(str(media_id)) is None

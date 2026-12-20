"""The `process_question` job: a listener's question -> transcribe -> pivot -> moderate ->
translate to the speaker's language (app/satsang_questions.py), driven with the same scripted AI
services as the message pipeline (tests/_fake_ai.py), through the same `_ai_client` seam.

Written before app/satsang_questions.py exists. The properties, from OPEN_QUESTIONS.md D1-D4:

- **Fail closed.** Only an ALLOW verdict ever puts a question in the speaker's queue. BLOCK, HOLD,
  NUDGE, an empty transcript, a wrong-script transcript and a service that is down all leave it out,
  and every verdict is recorded in `question_events`.
- **Resumable.** Each stage is stored before the next, so a run that dies resumes after the last
  stage that finished and does not pay for it again; a run after a verdict never asks for a second.
- **A settled question is left alone**, and so is one whose satsang is over: no inference is spent.

These are unit tests of the handler against a real Postgres with a scripted AI. They are not a
test of the real speech, translation or moderation services, and the kill below is an exception
raised where a process would have died, not a killed process (the last test kills a real one).
"""

import hashlib
import os
import secrets
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from contracts.ai.moderation import ModerationAction, ModerationLabel
from sqlalchemy import select

from app import pipeline, satsang_questions
from app.ai_client import AiCallError
from app.config import get_settings
from app.db.models import MediaObject
from app.db.models import User as DbUser
from app.db.satsang import SatsangSession
from app.db.satsang_questions import (
    QuestionEvent,
    add_question_event,
    create_question,
    end_satsang_questions,
    get_question,
    list_for_speaker,
    withdraw_question,
)
from tests._fake_ai import FakeAi
from tests.conftest import TEST_DATABASE_URL

WRONG_SCRIPT = ("इसायंद्रम एदू गंतलकू आलेम लो बजनू", "te")  # Devanagari, labelled Telugu

# --- harness -----------------------------------------------------------------------------------


@pytest.fixture
def fake(tmp_path, monkeypatch):
    ai = FakeAi(audio_dir=tmp_path)
    monkeypatch.setattr(pipeline, "_ai_client", lambda: ai.client())
    monkeypatch.setattr(get_settings(), "AI_RENDER_AUDIO_ROOT", str(tmp_path))
    monkeypatch.setattr(get_settings(), "AI_AUDIO_MOUNT_ROOT", None)
    return ai


@pytest.fixture
def script_guard(monkeypatch):
    monkeypatch.setattr(get_settings(), "PIPELINE_SCRIPT_CHECK_ENABLED", True)
    monkeypatch.setattr(get_settings(), "PIPELINE_SCRIPT_MIN_SHARE", 0.5)


def _person(db_session, name, language="te", role="elder"):
    user = DbUser(name=name, preferred_language=language, role=role)
    db_session.add(user)
    db_session.flush()
    return user


def _satsang(db_session, *, speaker_language="te", status="live"):
    speaker = _person(db_session, "Swami Ananda", speaker_language)
    creator = _person(db_session, "Moderator", role="moderator")
    now = datetime.now(UTC)
    row = SatsangSession(
        title="Thursday discourse",
        speaker_user_id=speaker.id,
        scheduled_start_at=now + timedelta(hours=1),
        stream_key_sha256=hashlib.sha256(secrets.token_urlsafe(32).encode()).hexdigest(),
        created_by=creator.id,
        status=status,
        started_at=now if status in ("live", "ended") else None,
        ended_at=now if status == "ended" else None,
    )
    db_session.add(row)
    db_session.commit()
    return row


def _question(db_session, satsang, *, kind="text", asker_language="te", source_lang="te", **extra):
    asker = _person(db_session, "Asha", asker_language)
    fields = {"kind": kind, "source_language": source_lang}
    if kind == "text":
        fields["text"] = extra.pop("text", "ఈ రోజు సత్సంగం ఎప్పుడు?")
    else:
        media = MediaObject(
            author_id=asker.id,
            format="wav_pcm16",
            sha256_hex=uuid.uuid4().hex + uuid.uuid4().hex,
            size_bytes=10,
        )
        db_session.add(media)
        db_session.flush()
        fields["media_object_id"] = media.id
    question = create_question(
        db_session, session_id=satsang.id, asker_id=asker.id, **fields, **extra
    )
    db_session.commit()
    return question


def _run(db_session, question):
    satsang_questions.handle_process_question(db_session, {"question_id": str(question.id)})
    db_session.commit()
    db_session.expire_all()
    return get_question(db_session, question.id)


def _events(db_session, question):
    return list(
        db_session.scalars(
            select(QuestionEvent)
            .where(QuestionEvent.question_id == question.id)
            .order_by(QuestionEvent.seq)
        )
    )


def _queue(db_session, satsang):
    db_session.expire_all()
    return list_for_speaker(db_session, satsang.id)


# --- the happy path, stage by stage ------------------------------------------------------------


def test_a_typed_question_in_the_speakers_language_skips_the_render(db_session, fake):
    satsang = _satsang(db_session, speaker_language="te")
    question = _question(db_session, satsang, asker_language="te", source_lang="te")

    done = _run(db_session, question)

    assert fake.stages() == ["pivot", "moderate"], "same language: nothing to render"
    assert done.status == "queued" and done.queued_at is not None
    assert (done.speaker_language, done.speaker_text) == ("te", question.text)
    assert done.pivot_text_en == fake.pivot_text
    assert [q.id for q in _queue(db_session, satsang)] == [question.id]


def test_a_question_is_translated_into_the_speakers_language(db_session, fake):
    satsang = _satsang(db_session, speaker_language="hi")
    question = _question(db_session, satsang, source_lang="te")

    done = _run(db_session, question)

    assert fake.stages() == ["pivot", "moderate", "render"]
    (render,) = fake.requests("render")
    assert render["target_languages"] == ["hi"] and render["pivot_text"] == fake.pivot_text
    assert (done.speaker_language, done.status) == ("hi", "queued")
    assert done.speaker_text == f"[hi] {fake.pivot_text}"  # what the fake render service returned


def test_a_speaker_in_a_language_the_pipeline_cannot_render_reads_the_english(db_session, fake):
    satsang = _satsang(db_session, speaker_language="fr")
    question = _question(db_session, satsang, source_lang="te")

    done = _run(db_session, question)

    assert fake.stages() == ["pivot", "moderate"]
    assert (done.speaker_language, done.speaker_text) == ("en", fake.pivot_text)


def test_a_spoken_question_is_transcribed_first_and_the_transcript_kept(db_session, fake):
    satsang = _satsang(db_session, speaker_language="te")
    question = _question(db_session, satsang, kind="voice", source_lang=None)

    done = _run(db_session, question)

    assert fake.stages() == ["transcribe", "pivot", "moderate"]
    assert (done.text, done.source_language) == tuple(fake.transcript)
    assert done.status == "queued"


def test_an_undeclared_spoken_question_gets_no_language_hint(db_session, fake):
    satsang = _satsang(db_session)
    question = _question(db_session, satsang, kind="voice", source_lang=None)

    _run(db_session, question)

    (request,) = fake.requests("transcribe")
    assert request.get("language_hint") is None


def test_a_typed_question_with_no_declared_language_uses_the_askers_own(db_session, fake):
    satsang = _satsang(db_session, speaker_language="te")
    question = _question(db_session, satsang, asker_language="hi", source_lang=None)

    done = _run(db_session, question)

    assert fake.requests("pivot")[0]["source_language"] == "hi"
    assert done.source_language == "hi"  # stored, so the speaker's card can say what it was


def test_the_verdict_is_recorded_even_when_it_allows(db_session, fake):
    satsang = _satsang(db_session)
    question = _question(db_session, satsang)

    _run(db_session, question)

    (event,) = _events(db_session, question)
    assert (event.actor_kind, event.action) == ("classifier", "ALLOW")
    assert event.model_version == "fake-moderation" and event.policy_version == "policy@fake"


# --- fail closed: what never reaches the speaker -----------------------------------------------


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        (ModerationAction.BLOCK, "blocked"),
        (ModerationAction.HOLD, "held"),
        (ModerationAction.NUDGE, "held"),  # the answer goes to a whole community: treated as a hold
    ],
)
def test_a_verdict_other_than_allow_keeps_the_question_from_the_speaker_and_is_recorded(
    db_session, fake, action, expected
):
    fake.action = action
    fake.label = ModerationLabel.D_DISPUTATIONAL
    satsang = _satsang(db_session)
    question = _question(db_session, satsang)

    done = _run(db_session, question)

    assert done.status == expected and done.queued_at is None and done.speaker_text is None
    assert _queue(db_session, satsang) == []
    assert fake.stages() == ["pivot", "moderate"], "no render for a question nobody will read"
    (event,) = _events(db_session, question)
    assert event.action == action.value and event.label == "D_DISPUTATIONAL"


def test_the_askers_notice_is_translated_into_their_language_and_stored(db_session, fake):
    fake.action = ModerationAction.HOLD
    fake.nudge_text = "Please keep to the practice."
    satsang = _satsang(db_session)
    question = _question(db_session, satsang, asker_language="hi")

    _run(db_session, question)

    (event,) = _events(db_session, question)
    assert (event.notice_text, event.notice_language) == ("[hi] Please keep to the practice.", "hi")
    assert fake.requests("render")[0]["target_languages"] == ["hi"]


def test_a_degraded_verdict_is_recorded_as_degraded(db_session, fake):
    fake.degraded_verdict = True
    fake.action = ModerationAction.HOLD
    satsang = _satsang(db_session)
    question = _question(db_session, satsang)

    _run(db_session, question)

    (event,) = _events(db_session, question)
    assert event.degraded and event.degraded_reason == "model_fallback"


def test_a_transcript_in_the_wrong_script_is_held_exactly_as_a_message_is(
    db_session, fake, script_guard
):
    fake.transcript = WRONG_SCRIPT
    satsang = _satsang(db_session)
    question = _question(db_session, satsang, kind="voice", source_lang=None)

    done = _run(db_session, question)

    assert done.status == "held"
    assert fake.stages() == ["transcribe"], "no translation, no verdict, no rendering of nonsense"
    assert (done.text, done.source_language) == WRONG_SCRIPT  # kept: whoever looks must see it
    (event,) = _events(db_session, question)
    assert (event.actor_kind, event.action) == ("system", "HOLD")
    assert "te" in event.rationale and "0%" in event.rationale and "Telugu" in event.rationale
    assert _queue(db_session, satsang) == []


def test_with_the_guard_off_a_wrong_script_question_goes_through_as_a_message_does(
    db_session, fake, monkeypatch
):
    monkeypatch.setattr(get_settings(), "PIPELINE_SCRIPT_CHECK_ENABLED", False)
    fake.transcript = WRONG_SCRIPT
    satsang = _satsang(db_session)
    question = _question(db_session, satsang, kind="voice", source_lang=None)

    assert _run(db_session, question).status == "queued"


def test_a_typed_question_is_never_script_checked(db_session, fake, script_guard):
    satsang = _satsang(db_session)
    question = _question(db_session, satsang, text="What is dharma?", source_lang="te")

    assert _run(db_session, question).status == "queued"


def test_a_question_nobody_could_hear_is_held(db_session, fake):
    fake.transcript = ("   ", "te")
    satsang = _satsang(db_session)
    question = _question(db_session, satsang, kind="voice", source_lang=None)

    done = _run(db_session, question)

    assert done.status == "held" and fake.stages() == ["transcribe"]
    (event,) = _events(db_session, question)
    assert event.actor_kind == "system" and "No speech" in event.rationale


def test_a_question_that_translates_to_nothing_is_held(db_session, fake):
    fake.pivot_text = "  "
    satsang = _satsang(db_session)
    question = _question(db_session, satsang)

    done = _run(db_session, question)

    assert done.status == "held" and fake.stages() == ["pivot"]


def test_a_spoken_question_whose_recording_is_gone_fails(db_session, fake):
    satsang = _satsang(db_session)
    question = _question(db_session, satsang, kind="voice", source_lang=None)
    db_session.execute(
        MediaObject.__table__.delete().where(MediaObject.id == question.media_object_id)
    )
    db_session.commit()

    done = _run(db_session, question)

    assert done.status == "failed" and fake.calls == []
    assert _queue(db_session, satsang) == []


def test_a_question_in_a_language_nobody_can_place_is_held_not_guessed(db_session, fake):
    satsang = _satsang(db_session)
    question = _question(db_session, satsang, asker_language="fr", source_lang=None)

    done = _run(db_session, question)

    assert done.status == "held" and fake.calls == []


# --- an AI service that is down ----------------------------------------------------------------


@pytest.mark.parametrize("stage", ["transcribe", "pivot", "moderate"])
def test_a_service_that_is_down_leaves_the_question_unshown_and_for_a_retry(
    db_session, fake, stage
):
    fake.errors[stage] = (503, {"code": "MODEL_LOAD_FAILED", "message": "loading"})
    satsang = _satsang(db_session)
    question = _question(db_session, satsang, kind="voice", source_lang=None)

    with pytest.raises(AiCallError) as info:
        satsang_questions.handle_process_question(db_session, {"question_id": str(question.id)})
    db_session.commit()

    assert info.value.retryable
    db_session.expire_all()
    assert get_question(db_session, question.id).status == "received"
    assert _queue(db_session, satsang) == [], "never shown unmoderated"


def test_a_failing_render_is_retried_and_never_queues_the_question_half_made(db_session, fake):
    fake.errors["render"] = (503, {"code": "MODEL_LOAD_FAILED", "message": "loading"})
    satsang = _satsang(db_session, speaker_language="hi")
    question = _question(db_session, satsang, source_lang="te")

    with pytest.raises(AiCallError):
        satsang_questions.handle_process_question(db_session, {"question_id": str(question.id)})
    db_session.commit()

    db_session.expire_all()
    assert get_question(db_session, question.id).status == "received"
    assert _queue(db_session, satsang) == []
    # The verdict was stored before the render, so the retry will not ask for a second one.
    assert [e.action for e in _events(db_session, question)] == ["ALLOW"]


def test_a_render_that_can_never_succeed_falls_back_to_the_english_the_speaker_is_told_is_english(
    db_session, fake
):
    fake.errors["render"] = (422, {"code": "UNSUPPORTED_LANGUAGE", "message": "no"})
    satsang = _satsang(db_session, speaker_language="hi")
    question = _question(db_session, satsang, source_lang="te")

    done = _run(db_session, question)

    assert done.status == "queued"
    assert (done.speaker_language, done.speaker_text) == ("en", fake.pivot_text)


# --- resumable: each stage stored before the next ----------------------------------------------


def test_a_retry_resumes_after_the_stage_that_failed_and_does_not_redo_earlier_ones(
    db_session, fake
):
    satsang = _satsang(db_session, speaker_language="hi")
    question = _question(db_session, satsang, kind="voice", source_lang=None)
    fake.errors["moderate"] = (503, {"code": "MODEL_LOAD_FAILED", "message": "loading"})
    with pytest.raises(AiCallError):
        satsang_questions.handle_process_question(db_session, {"question_id": str(question.id)})
    db_session.commit()
    assert fake.stages() == ["transcribe", "pivot", "moderate"]
    db_session.expire_all()
    stored = get_question(db_session, question.id)
    assert stored.text and stored.pivot_text_en and stored.status == "received"

    fake.errors.clear()
    fake.calls.clear()
    done = _run(db_session, question)

    assert fake.stages() == ["moderate", "render"], "transcribe and pivot must not be redone"
    assert done.status == "queued"


def test_a_run_resumed_after_a_verdict_does_not_ask_for_a_second_one(db_session, fake):
    satsang = _satsang(db_session, speaker_language="hi")
    question = _question(db_session, satsang, source_lang="te")
    fake.errors["render"] = (503, {"code": "MODEL_LOAD_FAILED", "message": "loading"})
    with pytest.raises(AiCallError):
        satsang_questions.handle_process_question(db_session, {"question_id": str(question.id)})
    db_session.commit()

    fake.errors.clear()
    fake.calls.clear()
    done = _run(db_session, question)

    assert fake.stages() == ["render"], "pivot and moderation are not paid for twice"
    assert done.status == "queued" and len(_events(db_session, question)) == 1


@pytest.mark.parametrize(
    ("action", "expected"), [("BLOCK", "blocked"), ("HOLD", "held"), ("NUDGE", "held")]
)
def test_a_crash_between_recording_a_verdict_and_applying_it_does_not_let_the_question_out(
    db_session, fake, action, expected
):
    satsang = _satsang(db_session)
    question = _question(db_session, satsang)
    add_question_event(
        db_session,
        question.id,
        actor_kind="classifier",
        label="D_DISPUTATIONAL",
        action=action,
        rationale="ruled before the crash",
        policy_version="p1",
        confidence=0.9,
        model_version="m1",
    )
    db_session.commit()  # the event is stored; the status move never happened

    done = _run(db_session, question)

    assert fake.calls == [], "no second opinion is bought"
    assert done.status == expected and _queue(db_session, satsang) == []


# --- nothing is paid for that nobody will read -------------------------------------------------


@pytest.mark.parametrize("how", ["withdrawn", "ended"])
def test_a_question_that_is_already_settled_calls_nothing_and_changes_nothing(
    db_session, fake, how
):
    satsang = _satsang(db_session)
    question = _question(db_session, satsang)
    if how == "withdrawn":
        withdraw_question(db_session, question.id)
    else:
        end_satsang_questions(db_session, satsang.id)
    db_session.commit()

    done = _run(db_session, question)

    assert fake.calls == []
    assert done.status == how.replace("ended", "unanswered")
    assert _events(db_session, question) == []


def test_a_job_that_runs_after_the_satsang_ended_spends_nothing_and_leaves_it_unanswered(
    db_session, fake
):
    satsang = _satsang(db_session)
    question = _question(db_session, satsang)
    db_session.execute(
        SatsangSession.__table__.update()
        .where(SatsangSession.id == satsang.id)
        .values(status="ended", ended_at=datetime.now(UTC))
    )
    db_session.commit()  # ended WITHOUT the end hook having swept the question

    done = _run(db_session, question)

    assert fake.calls == []
    assert done.status == "unanswered" and _queue(db_session, satsang) == []


def test_a_job_for_a_question_that_does_not_exist_does_nothing(db_session, fake):
    satsang_questions.handle_process_question(db_session, {"question_id": str(uuid.uuid4())})
    assert fake.calls == []


# --- a real process, killed ---------------------------------------------------------------------

_CHILD = """
import os, sys, tempfile
from pathlib import Path
from app import pipeline, satsang_questions
from app.db.base import SessionLocal
from tests._fake_ai import FakeAi

stage, question_id, log = sys.argv[1], sys.argv[2], sys.argv[3]


def on_call(called):
    with open(log, "a") as handle:  # what this process paid for, even if it dies on the next line
        handle.write(called + "\\n")
    if called == stage:
        os._exit(137)  # the process dies here


ai = FakeAi(audio_dir=Path(tempfile.mkdtemp()))
ai.on_call = on_call
pipeline._ai_client = lambda: ai.client()
with SessionLocal() as session:
    satsang_questions.handle_process_question(session, {"question_id": question_id})
print("finished without being killed")
"""


def _kill_at(stage: str, question, log: Path) -> subprocess.CompletedProcess:
    """A child process that runs the job and hard-exits (os._exit(137): no finally, no rollback, no
    cleanup, as a killed worker) at the moment `stage` is called on the scripted AI. `log` gets one
    line per stage it called, written before the exit."""
    repo_root = Path(__file__).resolve().parents[3]
    env = {
        **os.environ,
        "DATABASE_URL": TEST_DATABASE_URL,
        "PYTHONPATH": os.pathsep.join([str(repo_root), os.getcwd()]),
    }
    return subprocess.run(
        [sys.executable, "-c", _CHILD, stage, str(question.id), str(log)],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )


def test_a_worker_killed_mid_job_resumes_and_does_not_redo_what_it_finished(
    db_session, fake, tmp_path
):
    # A real child process dies twice, at the moment of two different stage calls, against the real
    # database; a third run, in this process, finishes. What each death left behind is read from
    # Postgres, and what each process paid for from the log it wrote before dying. This is a process
    # dying, not a Docker container killed, and not the worker loop's lease and reclaim
    # (tests/test_job_hardening.py).
    satsang = _satsang(db_session, speaker_language="hi")
    question = _question(db_session, satsang, source_lang="te")
    log_1, log_2 = tmp_path / "child1.log", tmp_path / "child2.log"

    first = _kill_at("moderate", question, log_1)  # pivot stored; moderation never came back
    assert first.returncode == 137, (first.stdout, first.stderr[-500:])
    assert log_1.read_text().split() == ["pivot", "moderate"]
    db_session.expire_all()
    left = get_question(db_session, question.id)
    assert left.status == "received" and left.pivot_text_en, "the pivot was stored before the kill"
    assert _events(db_session, question) == [], "no verdict yet"
    assert _queue(db_session, satsang) == []

    second = _kill_at("render", question, log_2)  # dies after the verdict, before the translation
    assert second.returncode == 137, (second.stdout, second.stderr[-500:])
    # The restarted process asked only for what the first never got: moderation, then the render
    # it died in. It did not pay for the pivot again.
    assert log_2.read_text().split() == ["moderate", "render"]
    db_session.expire_all()
    assert get_question(db_session, question.id).status == "received"
    assert [e.action for e in _events(db_session, question)] == ["ALLOW"], "verdict stored first"
    assert _queue(db_session, satsang) == [], "killed before it was queued: still never shown"

    done = _run(db_session, question)  # this process finishes it

    assert fake.stages() == ["render"], "no pivot and no second verdict after two deaths"
    assert done.status == "queued" and len(_events(db_session, question)) == 1
    assert [q.id for q in _queue(db_session, satsang)] == [question.id]

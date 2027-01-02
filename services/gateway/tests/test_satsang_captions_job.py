"""The `render_caption` job: a speaker's card -> pivot (if it is not English) -> render into each listener
language (app/satsang_captions.py), driven with the same scripted AI services as the message pipeline
(tests/_fake_ai.py), through the same `_ai_client` seam.

Written before app/satsang_captions.py exists. The properties, from OPEN_QUESTIONS W12-0 (W12-2, W12-3):

- **Each language is its own call and is saved as it finishes**, so one slow or failed language never
  blocks the others, and a listener of a finished language does not wait for a slow one.
- **Resumable.** What is already made is not made again: a run that dies resumes with the languages
  still pending, and the pivot is not asked for twice. The last test kills a real process.
- **A card in a language the pipeline cannot read, or one that is cleared, costs no inference.**
- **Render down is not an error the listener sees**: a language that cannot be made is settled with the
  card's own words and a reason, so the card still goes out (W12-3).

These are unit tests of the handler against a real Postgres with a scripted AI. They are not a test of
the real translation or speech services (GATE_WEEK11 and the measurement in the PR are), and the kill
in the last test is a process dying, not a Docker container killed.
"""

import hashlib
import json
import os
import secrets
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import sqlalchemy as sa
from contracts.chat.common import AudioFormat  # noqa: F401  (the audio is a WAV the fake writes)

from app import pipeline, satsang_captions
from app.ai_client import AiCallError
from app.config import get_settings
from app.db.models import MediaObject
from app.db.models import User as DbUser
from app.db.satsang import SatsangSession
from app.db.satsang_captions import (
    CaptionCard,
    CaptionRendering,
    clear_card,
    create_card,
    get_card,
    pending_languages,
    renderings_of,
    show_card,
)
from tests._fake_ai import FakeAi
from tests.conftest import TEST_DATABASE_URL

NOW = datetime(2026, 12, 21, 9, 30, tzinfo=UTC)


class _Died(BaseException):
    """A process dying mid-call, in-process: a BaseException is not caught by `except Exception`, so
    nothing in the job can swallow it, as nothing can swallow a SIGKILL."""


class LanguageAi(FakeAi):
    """The scripted AI, with a say per render LANGUAGE: `down` answers 503 (a service that is not
    there: retryable), `bad` answers 422 (a request that will never work: not retryable)."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.down: set[str] = set()
        self.bad: set[str] = set()

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("render"):
            body = json.loads(request.content)
            language = body["target_languages"][0]
            for failing, status, code in (
                (self.down, 503, "INTERNAL_ERROR"),
                (self.bad, 422, "UNSUPPORTED_LANGUAGE"),
            ):
                if language in failing:
                    self.calls.append(("render", body))
                    return httpx.Response(
                        status, json={"code": code, "message": f"{language} is {status}"}
                    )
        return super()._handle(request)

    def render_targets(self) -> list[list[str]]:
        return [body["target_languages"] for body in self.requests("render")]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    ai = LanguageAi(audio_dir=tmp_path)
    monkeypatch.setattr(pipeline, "_ai_client", lambda: ai.client())
    monkeypatch.setattr(get_settings(), "AI_RENDER_AUDIO_ROOT", str(tmp_path))
    monkeypatch.setattr(get_settings(), "AI_AUDIO_MOUNT_ROOT", None)
    return ai


def _person(db_session, name, language="te", role="elder"):
    user = DbUser(name=name, preferred_language=language, role=role)
    db_session.add(user)
    db_session.flush()
    return user


def _satsang(db_session, *, speaker_language="te", status="live"):
    speaker = _person(db_session, "Swami Ananda", speaker_language)
    creator = _person(db_session, "Moderator", role="moderator")
    row = SatsangSession(
        title="Thursday discourse",
        speaker_user_id=speaker.id,
        scheduled_start_at=datetime.now(UTC) + timedelta(hours=1),
        stream_key_sha256=hashlib.sha256(secrets.token_urlsafe(32).encode()).hexdigest(),
        created_by=creator.id,
        status=status,
        started_at=datetime.now(UTC) if status == "live" else None,
    )
    db_session.add(row)
    db_session.commit()
    return row


def _card(db_session, satsang, *, text="సత్యమే జయిస్తుంది.", source="te", languages=("hi",), **kw):
    card = create_card(
        db_session,
        session_id=satsang.id,
        author_id=satsang.speaker_user_id,
        text=text,
        source_language=source,
        languages=languages,
        **kw,
    )
    db_session.commit()
    return card


def _run(db_session, card):
    satsang_captions.handle_render_card(db_session, {"card_id": str(card.id)})
    db_session.expire_all()
    return get_card(db_session, card.id)


def _rows(db_session, card):
    return {r.language: r for r in renderings_of(db_session, card.id)}


# --- the stages ----------------------------------------------------------------------------------------


def test_a_telugu_card_is_pivoted_once_then_rendered_into_hindi(db_session, fake) -> None:
    card = _card(db_session, _satsang(db_session))
    done = _run(db_session, card)
    assert fake.stages() == ["pivot", "render"]
    assert fake.requests("pivot")[0]["source_language"] == "te"
    assert fake.requests("render")[0] == {
        "contract_version": fake.requests("render")[0]["contract_version"],
        "pivot_text": fake.pivot_text,
        "target_languages": ["hi"],
    }
    assert done.pivot_text_en == fake.pivot_text and done.status == "ready"
    hindi = _rows(db_session, card)["hi"]
    assert (hindi.status, hindi.text, hindi.translated) == ("done", f"[hi] {fake.pivot_text}", True)
    assert hindi.audio_media_object_id is not None
    assert db_session.get(MediaObject, hindi.audio_media_object_id) is not None


def test_an_english_card_needs_no_pivot_and_each_language_is_its_own_call(db_session, fake) -> None:
    card = _card(
        db_session,
        _satsang(db_session, speaker_language="en"),
        text="Truth",
        source="en",
        languages=("hi", "te"),
    )
    done = _run(db_session, card)
    assert fake.stages() == ["render", "render"]
    assert fake.render_targets() == [["hi"], ["te"]]
    assert fake.requests("render")[0]["pivot_text"] == "Truth"  # the card's own English
    assert done.status == "ready" and done.pivot_text_en is None
    assert {lang: r.status for lang, r in _rows(db_session, card).items()} == {
        "hi": "done",
        "te": "done",
    }


def test_a_card_the_pipeline_cannot_read_costs_no_inference(db_session, fake) -> None:
    card = _card(
        db_session,
        _satsang(db_session),
        text="सत्यमेव जयते",
        source="sa",
        languages=(),
        translatable=False,
    )
    done = _run(db_session, card)
    assert fake.calls == [] and done.status == "ready"


def test_a_cleared_card_is_left_alone(db_session, fake) -> None:
    card = _card(db_session, _satsang(db_session))
    clear_card(db_session, card.id, now=NOW)
    db_session.commit()
    done = _run(db_session, card)
    assert fake.calls == [] and done.status == "cleared"
    assert pending_languages(db_session, card.id) == ["hi"]


@pytest.mark.parametrize("stage", ["pivot", "render"])
@pytest.mark.parametrize("status", [200, 422])
def test_a_speaker_erased_while_the_card_is_being_made_leaves_nothing_behind(
    db_session, fake, monkeypatch, stage, status
) -> None:
    """The card is deleted while the AI service works: the job ends quietly and stores no voice."""
    card = _card(db_session, _satsang(db_session))
    author_id, real = card.author_id, fake._handle

    def erase_then_answer(request):
        if request.url.path.endswith(stage):
            db_session.execute(sa.delete(CaptionCard).where(CaptionCard.author_id == author_id))
            db_session.commit()
            if status != 200:
                return httpx.Response(status, json={"code": "E_INVALID_INPUT", "message": "no"})
        return real(request)

    monkeypatch.setattr(fake, "_handle", erase_then_answer)
    satsang_captions.handle_render_card(db_session, {"card_id": str(card.id)})
    assert db_session.scalar(sa.select(sa.func.count()).select_from(CaptionRendering)) == 0
    assert db_session.scalar(sa.select(sa.func.count()).select_from(MediaObject)) == 0


def test_a_card_shown_while_it_is_still_rendering_keeps_rendering_and_stays_shown(
    db_session, fake
) -> None:
    card = _card(db_session, _satsang(db_session))
    assert show_card(db_session, card.id, now=NOW, delay_s=15, lifetime_s=120)
    db_session.commit()
    done = _run(db_session, card)
    assert done.status == "shown", "ready is a state before showing, not after"
    assert _rows(db_session, card)["hi"].status == "done"


def test_a_language_without_a_voice_is_stored_text_only_and_without_audio(db_session, fake) -> None:
    fake.tts_languages = {"te"}
    card = _card(
        db_session,
        _satsang(db_session, speaker_language="en"),
        text="Truth",
        source="en",
        languages=("hi", "te"),
    )
    _run(db_session, card)
    rows = _rows(db_session, card)
    assert (rows["hi"].degraded_reason, rows["hi"].audio_media_object_id) == ("text_only", None)
    assert rows["hi"].translated is True, "the text is in Hindi; only the voice is missing"
    assert rows["te"].degraded_reason is None and rows["te"].audio_media_object_id is not None


# --- one language does not block another; render down; the pivot down ----------------------------------------


def test_a_language_that_is_down_does_not_block_the_others_and_is_retried(db_session, fake) -> None:
    card = _card(
        db_session,
        _satsang(db_session, speaker_language="en"),
        text="Truth",
        source="en",
        languages=("hi", "te"),
    )
    fake.down = {"hi"}
    with pytest.raises(AiCallError):  # so the worker backs off and runs it again
        satsang_captions.handle_render_card(db_session, {"card_id": str(card.id)})
    db_session.rollback()
    rows = _rows(db_session, card)
    assert rows["te"].status == "done" and rows["hi"].status == "pending"
    assert get_card(db_session, card.id).status == "preparing"


def test_a_resumed_run_makes_only_what_is_left(db_session, fake) -> None:
    card = _card(
        db_session,
        _satsang(db_session, speaker_language="en"),
        text="Truth",
        source="en",
        languages=("hi", "te"),
    )
    fake.down = {"hi"}
    with pytest.raises(AiCallError):
        satsang_captions.handle_render_card(db_session, {"card_id": str(card.id)})
    db_session.rollback()
    fake.down = set()
    done = _run(db_session, card)
    assert fake.render_targets() == [["hi"], ["te"], ["hi"]], "te was made once, hi was retried"
    assert done.status == "ready"


def test_a_language_that_can_never_be_made_is_settled_with_the_cards_own_words(
    db_session, fake
) -> None:
    card = _card(
        db_session,
        _satsang(db_session, speaker_language="en"),
        text="Truth",
        source="en",
        languages=("hi", "te"),
    )
    fake.bad = {"hi"}
    done = _run(db_session, card)  # no raise: there is nothing to retry
    hindi = _rows(db_session, card)["hi"]
    assert (hindi.status, hindi.text, hindi.translated, hindi.degraded_reason) == (
        "done",
        "Truth",
        False,
        "render_down",
    )
    assert hindi.audio_media_object_id is None
    assert _rows(db_session, card)["te"].translated is True
    assert done.status == "ready"


def test_the_pivot_down_means_nothing_is_rendered_and_the_job_is_retried(db_session, fake) -> None:
    card = _card(db_session, _satsang(db_session))
    fake.errors["pivot"] = (503, {"code": "INTERNAL_ERROR", "message": "mt is down"})
    with pytest.raises(AiCallError):
        satsang_captions.handle_render_card(db_session, {"card_id": str(card.id)})
    db_session.rollback()
    assert fake.stages() == ["pivot"], "no render without the English"
    assert get_card(db_session, card.id).status == "preparing"
    fake.errors.clear()
    done = _run(db_session, card)  # the next attempt
    assert done.status == "ready" and fake.stages() == ["pivot", "pivot", "render"]


# --- killed -------------------------------------------------------------------------------------------------


def test_each_language_is_saved_as_it_finishes(db_session, fake) -> None:
    card = _card(
        db_session,
        _satsang(db_session, speaker_language="en"),
        text="Truth",
        source="en",
        languages=("hi", "te"),
    )
    calls = {"render": 0}

    def die_on_the_second_render(stage: str) -> None:
        if stage == "render":
            calls["render"] += 1
            if calls["render"] == 2:
                raise _Died

    fake.on_call = die_on_the_second_render
    with pytest.raises(_Died):
        satsang_captions.handle_render_card(db_session, {"card_id": str(card.id)})
    db_session.rollback()  # what dying does to an open transaction
    rows = _rows(db_session, card)
    assert rows["hi"].status == "done" and rows["te"].status == "pending", (
        "hi was committed before te began"
    )


_CHILD = """
import os, sys, tempfile
from pathlib import Path
from app import pipeline, satsang_captions
from app.db.base import SessionLocal
from tests._fake_ai import FakeAi

card_id, die_on, log = sys.argv[1], int(sys.argv[2]), sys.argv[3]
count = {"render": 0}


def on_call(called):
    with open(log, "a") as handle:  # what this process paid for, even if it dies on the next line
        handle.write(called + "\\n")
    if called == "render":
        count["render"] += 1
        if count["render"] == die_on:
            os._exit(137)  # the process dies here


ai = FakeAi(audio_dir=Path(tempfile.mkdtemp()))
ai.on_call = on_call
pipeline._ai_client = lambda: ai.client()
with SessionLocal() as session:
    satsang_captions.handle_render_card(session, {"card_id": card_id})
print("finished without being killed")
"""


def _kill_at_render(card, number: int, log: Path) -> subprocess.CompletedProcess:
    """A child process that runs the job and hard-exits (os._exit(137): no finally, no rollback) at the
    `number`th render call. `log` gets one line per AI call, written before the exit."""
    repo_root = Path(__file__).resolve().parents[3]
    env = {
        **os.environ,
        "DATABASE_URL": TEST_DATABASE_URL,
        "PYTHONPATH": os.pathsep.join([str(repo_root), os.getcwd()]),
    }
    return subprocess.run(
        [sys.executable, "-c", _CHILD, str(card.id), str(number), str(log)],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )


def test_a_worker_killed_mid_render_resumes_and_does_not_redo_what_it_finished(
    db_session, fake, tmp_path
) -> None:
    # A real child process dies at the second render call, against the real database; this process
    # then finishes the card. What the death left behind is read from Postgres, and what each process
    # paid for from the log the child wrote before dying. A process dying, not a container killed, and
    # not the worker loop's lease and reclaim (tests/test_job_hardening.py).
    satsang = _satsang(db_session, speaker_language="en")
    card = _card(db_session, satsang, text="Truth", source="en", languages=("hi", "te"))
    log = tmp_path / "child.log"

    killed = _kill_at_render(card, 2, log)
    assert killed.returncode == 137, (killed.stdout, killed.stderr[-500:])
    assert log.read_text().split() == ["render", "render"], (
        "hi was asked for, te was asked for and died"
    )
    db_session.expire_all()
    rows = _rows(db_session, card)
    assert rows["hi"].status == "done", "hi was committed before the process died"
    assert rows["te"].status == "pending"
    assert get_card(db_session, card.id).status == "preparing"

    done = _run(db_session, card)  # this process finishes it

    assert fake.render_targets() == [["te"]], "only the language that was left"
    assert done.status == "ready"
    assert {lang: r.status for lang, r in _rows(db_session, card).items()} == {
        "hi": "done",
        "te": "done",
    }

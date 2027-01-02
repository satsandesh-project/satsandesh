"""The pranam jobs: what the computer does before a person sees a pranam, how it gives way to
voice messages, the words after an approval, and a job that died. Real Postgres, scripted AI
(tests/_fake_ai.py): no real model is involved anywhere here."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from contracts.ai.moderation import ModerationAction, ModerationLabel

from app import jobs, pipeline, pranams_job
from app.ai_client import AiCallError
from app.config import get_settings
from app.db import pranams as store
from app.db.models import Job, MediaObject
from app.db.repository import enqueue_job
from app.erasure import erase_user
from tests._fake_ai import FakeAi
from tests._pranams import announcement, circle, person, pranam

DOWN = (503, {"code": "MODEL_LOAD_FAILED", "message": "not loaded", "stage": "transcribe"})


@pytest.fixture()
def fake(monkeypatch, tmp_path):
    ai = FakeAi(audio_dir=tmp_path)
    ai.transcript = ("నమస్కారం స్వామీజీ", "te")
    ai.pivot_text = "Salutations, Swamiji"
    monkeypatch.setattr(pipeline, "_ai_client", lambda: ai.client())
    monkeypatch.setattr(get_settings(), "AI_AUDIO_MOUNT_ROOT", None)
    return ai


@pytest.fixture()
def script_guard(monkeypatch):
    monkeypatch.setattr(get_settings(), "PIPELINE_SCRIPT_CHECK_ENABLED", True)


def _new(db, **fields):
    who = person(db)
    [message] = announcement(db, circle(db, who))
    return pranam(db, message, who, **fields)


def _run(db, row):
    pranams_job.handle_process_pranam(db, {"pranam_id": str(row.id)})
    db.expire_all()
    return store.get_pranam(db, row.id)


def _notes(db, row):
    return [e.note for e in store.events_of(db, row.id) if e.actor_kind == "system"]


def _jobs(db, job_type=pranams_job.JOB_TYPE):
    db.expire_all()
    return list(db.scalars(sa.select(Job).where(Job.job_type == job_type)))


# --- the check ----------------------------------------------------------------------------------


def test_it_is_heard_translated_judged_and_left_for_a_person(db_session, fake):
    done = _run(db_session, _new(db_session))

    assert fake.stages() == ["transcribe", "pivot", "moderate"], "and no render: nobody approved it"
    assert (done.status, done.source_language) == ("waiting", "te")
    assert done.transcript == "నమస్కారం స్వామీజీ" and done.pivot_text_en == "Salutations, Swamiji"
    assert done.decided_by is None
    [advice] = store.events_of(db_session, done.id)
    assert (advice.actor_kind, advice.label, advice.action) == (
        "classifier",
        "A_DEVOTIONAL",
        "ALLOW",
    )


@pytest.mark.parametrize("action", list(ModerationAction))
def test_whatever_the_verdict_it_waits_for_a_person(db_session, fake, action):
    fake.action, fake.label = action, ModerationLabel.E_HARMFUL
    done = _run(db_session, _new(db_session))
    assert done.status == "waiting"
    assert [e.action for e in store.events_of(db_session, done.id)] == [action.value]


@pytest.mark.parametrize(
    ("script", "note"),
    [
        (lambda ai: setattr(ai, "transcript", ("   ", "te")), "No speech"),
        (lambda ai: setattr(ai, "transcript", ("Namaskaram", "te")), "script"),
        (
            lambda ai: (
                setattr(ai, "guess_unsupported", "nn"),
                setattr(ai, "reject_even_with_hint", True),
            ),
            "could not check",
        ),
        (lambda ai: setattr(ai, "pivot_text", " "), "translated to nothing"),
        (
            lambda ai: ai.errors.update(
                moderate=(422, {"code": "INVALID_INPUT", "message": "no", "stage": "moderate"})
            ),
            "could not check",
        ),
    ],
    ids=["empty speech", "wrong script", "unknown language", "empty pivot", "refused"],
)
def test_what_the_computer_cannot_check_still_reaches_a_person(
    db_session, fake, script_guard, script, note
):
    script(fake)
    done = _run(db_session, _new(db_session))
    assert done.status == "waiting"
    [said] = _notes(db_session, done)
    assert note in said
    assert not [e for e in store.events_of(db_session, done.id) if e.actor_kind == "classifier"]


def test_a_recording_already_swept_is_noted_not_an_error(db_session, fake):
    row = _new(db_session)
    db_session.delete(db_session.get(MediaObject, row.media_object_id))
    db_session.commit()
    done = _run(db_session, row)
    assert done.status == "waiting" and fake.calls == []
    assert "recording" in _notes(db_session, done)[0]


def test_a_restart_repeats_nothing_already_stored(db_session, fake):
    row = _new(db_session)
    fake.errors["moderate"] = DOWN
    with pytest.raises(AiCallError):
        _run(db_session, row)
    db_session.rollback()
    assert store.get_pranam(db_session, row.id).status == "received"
    fake.calls.clear()
    fake.errors.clear()

    assert _run(db_session, row).status == "waiting"
    assert fake.stages() == ["moderate"]


@pytest.mark.parametrize("move", ["withdraw", "finish_checking"])
def test_one_that_is_no_longer_being_checked_costs_nothing(db_session, fake, move):
    row = _new(db_session)
    getattr(store, move)(db_session, row.id)
    db_session.commit()
    _run(db_session, row)
    assert fake.calls == []


STAGES = ["transcribe", "pivot", "moderate"]


@pytest.mark.parametrize("during", STAGES)
def test_withdrawn_while_the_computer_listens_stays_withdrawn(db_session, fake, engine, during):
    row = _new(db_session)

    def withdraw_during(stage):
        if stage == during:
            with sa.orm.Session(engine) as other:
                store.withdraw(other, row.id)
                other.commit()

    fake.on_call = withdraw_during
    done = _run(db_session, row)
    assert done.status == "withdrawn" and store.events_of(db_session, done.id) == []
    assert fake.stages() == STAGES[: STAGES.index(during) + 1]  # nothing more was asked


@pytest.mark.parametrize("during", STAGES)
def test_an_author_erased_while_the_computer_listens_leaves_nothing(
    db_session, fake, engine, during
):
    row = _new(db_session)
    author_id, admin = row.author_id, person(db_session, "Office", "admin")

    def erase_during(stage):
        if stage == during:
            with sa.orm.Session(engine) as other:
                erase_user(other, author_id, by=admin.id, now=datetime.now(UTC))
                other.commit()

    fake.on_call = erase_during
    pranams_job.handle_process_pranam(db_session, {"pranam_id": str(row.id)})
    for table in (store.Pranam, store.PranamEvent):
        assert db_session.scalar(sa.select(sa.func.count()).select_from(table)) == 0


# --- a job that died ----------------------------------------------------------------------------


def _job_for(db, row, status="queued"):
    job = enqueue_job(db, job_type=pranams_job.JOB_TYPE, payload={"pranam_id": str(row.id)})
    job.status = status
    db.commit()
    return job


def _age(db, row, minutes):
    db.execute(
        sa.text("UPDATE pranams SET created_at = now() - make_interval(mins => :m) WHERE id = :id"),
        {"m": minutes, "id": row.id},
    )
    db.commit()


def test_a_dead_or_long_overdue_job_sends_its_pranam_to_a_person(db_session):
    dead, overdue, fresh, retried = (_new(db_session) for _ in range(4))
    _job_for(db_session, dead, "dead")
    _job_for(db_session, overdue)
    _age(db_session, overdue, pranams_job.STALE_AFTER_MINUTES + 1)
    _job_for(db_session, fresh)
    _age(db_session, fresh, pranams_job.GIVE_WAY_FOR_MINUTES + 1)  # behind a queue: not lost
    _job_for(db_session, retried, "dead")
    _job_for(db_session, retried)  # the latest job is what counts

    assert pranams_job.sweep_dead_pranams(db_session) == 2
    db_session.expire_all()
    for row in (dead, overdue):
        assert store.get_pranam(db_session, row.id).status == "waiting"
        assert "not checked" in _notes(db_session, row)[0]
    for row in (fresh, retried):
        assert store.get_pranam(db_session, row.id).status == "received"
    assert pranams_job.sweep_dead_pranams(db_session) == 0


def test_looking_for_dead_jobs_is_two_queries_however_many_wait(db_session, engine):
    def queries():
        seen = []
        hook = lambda *args: seen.append(args[2])
        sa.event.listen(engine, "before_cursor_execute", hook)
        try:
            pranams_job.sweep_dead_pranams(db_session)
        finally:
            sa.event.remove(engine, "before_cursor_execute", hook)
        return len(seen)

    _job_for(db_session, _new(db_session))
    one = queries()
    for _ in range(9):
        _job_for(db_session, _new(db_session))
    assert (one, queries()) == (2, 2)


# --- giving way ---------------------------------------------------------------------------------


def _spoken(db, job_type="process_message", later=timedelta(0)):
    enqueue_job(
        db,
        job_type=job_type,
        payload={"message_id": str(uuid.uuid4())},
        next_attempt_at=datetime.now(UTC) + later,
    )
    db.commit()


@pytest.mark.parametrize("job_type", ["process_message", "process_question"])
def test_it_gives_way_to_a_spoken_message_or_question_that_is_due(db_session, fake, job_type):
    row = _new(db_session)
    _spoken(db_session, job_type)
    before = datetime.now(UTC)

    assert _run(db_session, row).status == "received" and fake.calls == []
    [again] = _jobs(db_session)
    assert (again.status, again.attempts) == ("queued", 0), "a new job: no attempt used up"
    assert again.payload == {"pranam_id": str(row.id)}
    wait = (again.next_attempt_at - before).total_seconds()
    assert 4 <= wait <= 8, wait


def test_one_that_is_not_due_yet_is_not_waited_for(db_session, fake):
    row = _new(db_session)
    _spoken(db_session, later=timedelta(minutes=5))
    assert _run(db_session, row).status == "waiting"


def test_after_half_an_hour_it_stops_giving_way(db_session, fake):
    row = _new(db_session)
    _spoken(db_session)
    _age(db_session, row, pranams_job.GIVE_WAY_FOR_MINUTES + 1)
    assert _run(db_session, row).status == "waiting"
    assert _jobs(db_session) == []


def test_fifty_pranams_queued_and_one_voice_message(db_session, fake, monkeypatch):
    # The real queue and the real claim, one job at a time, as the one worker does it. The message's
    # own handler is a stand-in: what is measured is the order, not the pipeline.
    order: list[str] = []
    who = person(db_session)
    home = circle(db_session, who)
    rows = []
    for number in range(50):
        [message] = announcement(db_session, home, text=f"announcement {number}")
        rows.append(pranam(db_session, message, who))
        _job_for(db_session, rows[-1])
    name = {str(row.id): f"pranam {number + 1}" for number, row in enumerate(rows)}

    def process_pranam(session, payload):
        already = len(fake.calls)
        pranams_job.handle_process_pranam(session, payload)
        did = "checked" if len(fake.calls) > already else "gave way"
        order.append(f"{name[payload['pranam_id']]}: {did}")

    def arrives(stage):  # the message lands while the first pranam is being listened to
        if stage == "transcribe" and len(fake.calls) == 1:
            with sa.orm.Session(db_session.get_bind()) as other:
                _spoken(other)

    fake.on_call = arrives
    monkeypatch.setitem(jobs._HANDLERS, pranams_job.JOB_TYPE, process_pranam)
    monkeypatch.setitem(
        jobs._HANDLERS, "process_message", lambda session, payload: order.append("VOICE MESSAGE")
    )
    while "VOICE MESSAGE" not in order:
        assert jobs._run_one_claimed_job(this_worker_id="test"), "the queue ran dry"

    print("\n" + "\n".join(order))
    before = order[: order.index("VOICE MESSAGE")]
    assert [line for line in before if line.endswith("checked")] == ["pranam 1: checked"]
    assert len(before) == 50, "the other 49 stepped aside, costing no AI call"
    assert len([j for j in _jobs(db_session) if j.status == "queued"]) == 49, "none is lost"


# --- the words, after an approval ---------------------------------------------------------------


def _shown(db, show_words=True, language="te", transcript="నమస్కారం", english="Salutations"):
    moderator = person(db, "Mod", "moderator")
    row = _new(db)
    store.save_transcript(db, row.id, transcript=transcript, source_language=language)
    store.save_pivot(db, row.id, pivot_text_en=english)
    store.finish_checking(db, row.id)
    store.approve(db, row.id, moderator_id=moderator.id, show_words=show_words)
    db.commit()
    db.expire_all()
    return store.get_pranam(db, row.id)


def _words(db, row):
    pranams_job.handle_render_pranam_words(db, {"pranam_id": str(row.id)})
    db.expire_all()
    return store.words_of(db, row.id)


def _media_count(db):
    return db.scalar(sa.select(sa.func.count()).select_from(MediaObject))


@pytest.mark.parametrize(
    ("language", "asked"), [("te", ["hi"]), ("hi", ["te"]), ("en", ["te", "hi"])]
)
def test_the_words_in_three_languages_and_no_audio_kept(db_session, fake, language, asked):
    row = _shown(db_session, language=language, transcript="as it was said")
    media = _media_count(db_session)

    words = _words(db_session, row)

    assert [r["target_languages"] for r in fake.requests("render")] == [asked]
    assert words[language] == "as it was said", "the author's own language is the transcript"
    if language != "en":
        assert words["en"] == "Salutations", "English is the pivot"
    for other in asked:
        assert words[other] == f"[{other}] Salutations"
    assert set(words) == {"en", "te", "hi"}
    assert _media_count(db_session) == media, "the text is kept and the voice dropped"


def test_run_twice_it_renders_once(db_session, fake):
    row = _shown(db_session)
    _words(db_session, row)
    _words(db_session, row)
    assert len(fake.requests("render")) == 1


@pytest.mark.parametrize("why", ["voice only", "removed", "withdrawn"])
def test_no_words_unless_it_is_on_the_wall_with_words(db_session, fake, why):
    row = _shown(db_session, show_words=why != "voice only")
    if why == "removed":
        store.remove(db_session, row.id, moderator_id=row.decided_by, reason="other")
    if why == "withdrawn":
        store.withdraw(db_session, row.id)
    db_session.commit()
    assert _words(db_session, row) == {} and fake.calls == []


@pytest.mark.parametrize(
    ("status", "raises"), [(503, AiCallError), (422, jobs.PermanentJobError)], ids=["down", "no"]
)
def test_a_failed_render_leaves_the_words_we_already_had(db_session, fake, status, raises):
    fake.errors["render"] = (status, {"code": "INVALID_INPUT", "message": "x", "stage": "render"})
    row = _shown(db_session)
    with pytest.raises(raises):
        _words(db_session, row)
    db_session.rollback()
    assert store.words_of(db_session, row.id) == {"te": "నమస్కారం", "en": "Salutations"}


def test_taken_back_while_it_is_translated_gets_no_more_words(db_session, fake, engine):
    row = _shown(db_session)

    def withdraw_during(stage):
        if stage == "render":
            with sa.orm.Session(engine) as other:
                store.withdraw(other, row.id)
                other.commit()

    fake.on_call = withdraw_during
    assert _words(db_session, row) == {"te": "నమస్కారం", "en": "Salutations"}

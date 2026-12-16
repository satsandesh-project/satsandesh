"""The `questions` and `question_events` tables: what the DATABASE enforces about a listener's question.

Runs against a migrated Postgres like the other store tests (`alembic upgrade head`,
`TEST_DATABASE_URL`); nothing is mocked. Every rule here is one the schema holds on its own, so a
bug in a route or in the job cannot leave a question in a state the contract
(contracts/chat/satsang.py, PR #206) says is impossible. Decisions: OPEN_QUESTIONS.md, "a
listener's question to the speaker" D1 (lifecycle), D4 (own audit table), D5 (order), D6 (limits).

The ones that matter most:

- **Order is the database's.** `ticket` is an identity column, so two questions arriving in the
  same instant get two different tickets with no lock, and a writer cannot choose one.
- **One open question per asker per satsang** is a partial unique index, so two taps racing cannot
  both win.
- **Only legal moves.** A trigger refuses any status change the lifecycle does not allow, so a
  retried job or a late finish cannot reopen a question somebody already ruled on.
- **The audit trail is append-only**, as `moderation_events` is.
"""

import hashlib
import secrets
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.models import MediaObject
from app.db.models import User as DbUser
from app.db.satsang import SatsangSession
from app.db.satsang_questions import (
    QUESTION_STATUSES,
    Question,
    QuestionAlreadyOpen,
    add_question_event,
    answer_question,
    block_question,
    count_asked,
    count_open,
    create_question,
    end_satsang_questions,
    fail_question,
    get_question,
    hold_question,
    latest_question_event,
    list_for_asker,
    list_for_speaker,
    questions_ahead,
    queue_question,
    save_pivot,
    save_transcript,
    withdraw_question,
)


def _person(db_session, name="Asha", role="elder", language="te"):
    user = DbUser(name=name, preferred_language=language, role=role)
    db_session.add(user)
    db_session.flush()
    return user


def _live_session(db_session, speaker=None):
    speaker = speaker or _person(db_session, "Swami Ananda")
    creator = _person(db_session, "Moderator", "moderator")
    row = SatsangSession(
        title="Thursday discourse",
        speaker_user_id=speaker.id,
        scheduled_start_at=datetime.now(UTC) + timedelta(hours=1),
        stream_key_sha256=hashlib.sha256(secrets.token_urlsafe(32).encode()).hexdigest(),
        created_by=creator.id,
        status="live",
        started_at=datetime.now(UTC),
    )
    db_session.add(row)
    db_session.flush()
    return row


def _ended_session(db_session):
    """Another satsang: only one may be live at a time, so the second one is already over."""
    speaker = _person(db_session, "Another speaker")
    creator = _person(db_session, "Another moderator", "moderator")
    row = SatsangSession(
        title="Last week",
        speaker_user_id=speaker.id,
        scheduled_start_at=datetime.now(UTC) - timedelta(days=7),
        stream_key_sha256=hashlib.sha256(secrets.token_urlsafe(32).encode()).hexdigest(),
        created_by=creator.id,
        status="ended",
        started_at=datetime.now(UTC) - timedelta(days=7),
        ended_at=datetime.now(UTC) - timedelta(days=7) + timedelta(hours=1),
    )
    db_session.add(row)
    db_session.flush()
    return row


def _audio(db_session, owner):
    media = MediaObject(
        author_id=owner.id,
        format="webm_opus",
        sha256_hex=hashlib.sha256(secrets.token_bytes(16)).hexdigest(),
        size_bytes=40_000,
    )
    db_session.add(media)
    db_session.flush()
    return media


def _ask(db_session, live, asker=None, **overrides):
    asker = asker or _person(db_session, "Asker")
    fields = {"kind": "text", "text": "What is dharma?", "source_language": "en"}
    fields.update(overrides)
    return create_question(db_session, session_id=live.id, asker_id=asker.id, **fields)


def _status(db_session, question_id):
    db_session.expire_all()
    return get_question(db_session, question_id).status


def _constraint(excinfo) -> str:
    return excinfo.value.orig.diag.constraint_name


def _event(**overrides):
    fields = {
        "actor_kind": "classifier",
        "label": "A_DEVOTIONAL",
        "action": "ALLOW",
        "rationale": "a question about practice",
        "policy_version": "p1",
        "confidence": 0.9,
        "model_version": "m1",
    }
    fields.update(overrides)
    return fields


# --- the order is the database's ---------------------------------------------------------------


def test_tickets_follow_the_order_the_questions_were_accepted(db_session):
    live = _live_session(db_session)
    first, second, third = (_ask(db_session, live) for _ in range(3))

    assert first.ticket < second.ticket < third.ticket


def test_a_question_that_clears_later_keeps_its_earlier_place(db_session):
    live = _live_session(db_session)
    slow, fast = _ask(db_session, live), _ask(db_session, live)
    save_pivot(db_session, fast.id, pivot_text_en="fast")
    queue_question(db_session, fast.id, speaker_language="te", speaker_text="fast")
    queue_question(db_session, slow.id, speaker_language="te", speaker_text="slow")

    shown = list_for_speaker(db_session, live.id)

    assert [q.id for q in shown] == [slow.id, fast.id]


def test_a_writer_cannot_choose_a_ticket(db_session):
    live = _live_session(db_session)
    asker = _person(db_session)

    with pytest.raises(DBAPIError) as excinfo:
        db_session.execute(
            text(
                "INSERT INTO questions (id, session_id, asker_id, kind, text, status, ticket) "
                "VALUES (:id, :s, :a, 'text', 'hello', 'received', 1)"
            ),
            {"id": uuid.uuid4(), "s": live.id, "a": asker.id},
        )

    assert "GENERATED ALWAYS" in str(excinfo.value.orig)


def test_two_questions_cannot_share_a_ticket_in_one_session(db_session):
    live = _live_session(db_session)
    one = _ask(db_session, live)
    asker = _person(db_session, "Second")

    with pytest.raises(IntegrityError) as excinfo:
        db_session.execute(
            text(
                "INSERT INTO questions (id, session_id, asker_id, kind, text, status, ticket) "
                "OVERRIDING SYSTEM VALUE "
                "VALUES (:id, :s, :a, 'text', 'hello', 'received', :t)"
            ),
            {"id": uuid.uuid4(), "s": live.id, "a": asker.id, "t": one.ticket},
        )

    assert _constraint(excinfo) == "uq_questions_session_ticket"


def test_two_questions_arriving_at_the_same_moment_get_two_tickets(db_session, engine):
    # Two real connections, released together by a barrier, each its own transaction. No lock and
    # no retry in the code under test: the identity column is what keeps them apart.
    live = _live_session(db_session)
    askers = [_person(db_session, "A"), _person(db_session, "B")]
    db_session.commit()
    barrier = threading.Barrier(2)
    tickets: list[int] = []

    def ask(asker_id):
        own = Session(engine)
        try:
            barrier.wait(timeout=10)
            question = create_question(
                own, session_id=live.id, asker_id=asker_id, kind="text", text="Hello"
            )
            own.commit()
            tickets.append(question.ticket)
        finally:
            own.close()

    threads = [threading.Thread(target=ask, args=(a.id,)) for a in askers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    assert len(tickets) == 2 and len(set(tickets)) == 2


# --- one open question per asker ---------------------------------------------------------------


def test_a_second_open_question_from_the_same_asker_is_refused(db_session):
    live = _live_session(db_session)
    asker = _person(db_session)
    _ask(db_session, live, asker)

    with pytest.raises(QuestionAlreadyOpen):
        _ask(db_session, live, asker, text="And another?")


def test_the_same_asker_may_ask_again_once_the_first_is_settled(db_session):
    live = _live_session(db_session)
    asker = _person(db_session)
    first = _ask(db_session, live, asker)
    hold_question(db_session, first.id)

    second = _ask(db_session, live, asker, text="Again?")

    assert second.id != first.id


def test_two_askers_and_two_satsangs_do_not_share_the_open_slot(db_session):
    live = _live_session(db_session)
    asker = _person(db_session)
    _ask(db_session, live, asker)

    _ask(db_session, live)  # someone else, same satsang
    other = _ended_session(db_session)
    _ask(db_session, other, asker)  # same asker, another satsang


def test_two_taps_racing_for_the_open_slot_have_exactly_one_winner(db_session, engine):
    live = _live_session(db_session)
    asker = _person(db_session)
    db_session.commit()
    winner = Session(engine)
    create_question(winner, session_id=live.id, asker_id=asker.id, kind="text", text="First")
    outcome: dict = {}

    def second_tap():
        loser = Session(engine)
        try:
            create_question(loser, session_id=live.id, asker_id=asker.id, kind="text", text="Dup")
            outcome["result"] = "created"
        except QuestionAlreadyOpen:
            outcome["result"] = "refused"
        finally:
            loser.close()

    thread = threading.Thread(target=second_tap)
    thread.start()
    time.sleep(0.5)
    still_waiting = thread.is_alive()  # blocked on the first's uncommitted row, not finished
    winner.commit()
    thread.join(timeout=20)
    winner.close()

    assert still_waiting
    assert outcome["result"] == "refused"
    with Session(engine) as check:
        assert count_open(check, live.id) == 1


# --- what a row may hold -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"status": "pending", "closed_at": "now"}, "ck_questions_status"),
        ({"kind": "video"}, "ck_questions_kind"),
        ({"text": None}, "ck_questions_text_kind_shape"),
        ({"text": ""}, "ck_questions_text_kind_shape"),
        ({"text": "x" * 301}, "ck_questions_text_kind_shape"),
        ({"source_language": "English"}, "ck_questions_source_language"),
        ({"speaker_language": "te"}, "ck_questions_speaker_fields_together"),
        ({"speaker_text": "తెలుగు"}, "ck_questions_speaker_fields_together"),
        ({"status": "queued", "queued_at": "now"}, "ck_questions_queued_needs_speaker_text"),
        # a status and the timestamps that must go with it
        ({"queued_at": "now"}, "ck_questions_queued_at"),
        (
            {"status": "queued", "speaker_language": "te", "speaker_text": "t"},
            "ck_questions_queued_at",
        ),
        ({"answered_at": "now"}, "ck_questions_answered_at_iff_answered"),
        ({"status": "held"}, "ck_questions_closed_at_iff_settled"),
        ({"closed_at": "now"}, "ck_questions_closed_at_iff_settled"),
    ],
)
def test_a_row_that_breaks_a_rule_is_refused_with_that_rule_named(
    db_session, overrides, constraint
):
    live = _live_session(db_session)
    asker = _person(db_session)
    fields = {"kind": "text", "text": "What is dharma?", "status": "received"}
    fields.update(overrides)
    for key in ("queued_at", "answered_at", "closed_at"):
        if fields.get(key) == "now":
            fields[key] = datetime.now(UTC) + timedelta(seconds=1)
    row = Question(session_id=live.id, asker_id=asker.id, **fields)
    db_session.add(row)

    with pytest.raises(IntegrityError) as excinfo:
        db_session.flush()

    assert _constraint(excinfo) == constraint


def test_every_stored_status_is_one_the_lifecycle_names():
    assert set(QUESTION_STATUSES) == {
        "received",
        "queued",
        "answered",
        "unanswered",
        "held",
        "blocked",
        "failed",
        "withdrawn",
    }


def test_a_typed_question_may_not_carry_audio_and_a_voice_one_may_start_empty(db_session):
    live = _live_session(db_session)
    asker = _person(db_session)
    media = _audio(db_session, asker)
    db_session.add(
        Question(
            session_id=live.id,
            asker_id=asker.id,
            kind="text",
            text="x",
            media_object_id=media.id,
        )
    )
    with pytest.raises(IntegrityError) as excinfo:
        db_session.flush()
    assert _constraint(excinfo) == "ck_questions_text_kind_shape"
    db_session.rollback()

    live = _live_session(db_session)
    asker = _person(db_session)
    voice = _ask(
        db_session,
        live,
        asker,
        kind="voice",
        text=None,
        media_object_id=_audio(db_session, asker).id,
    )
    assert voice.text is None  # the transcript arrives with the job


def test_a_voice_question_without_audio_is_refused_before_it_is_written(db_session):
    live = _live_session(db_session)

    with pytest.raises(ValueError):
        _ask(db_session, live, kind="voice", text=None)


# --- the foreign keys --------------------------------------------------------------------------


def test_a_question_must_name_a_real_satsang_asker_and_recording(db_session):
    live = _live_session(db_session)
    asker = _person(db_session)
    for overrides in (
        {"session_id": uuid.uuid4()},
        {"asker_id": uuid.uuid4()},
        {"kind": "voice", "text": None, "media_object_id": uuid.uuid4()},
    ):
        fields = {"session_id": live.id, "asker_id": asker.id, "kind": "text", "text": "x"}
        fields.update(overrides)
        db_session.add(Question(**fields))
        with pytest.raises(IntegrityError) as excinfo:
            db_session.flush()
        assert excinfo.value.orig.diag.constraint_name.startswith("questions_")
        db_session.rollback()
        live = _live_session(db_session)
        asker = _person(db_session)


def test_a_satsang_with_questions_cannot_be_deleted(db_session):
    live = _live_session(db_session)
    _ask(db_session, live)

    with pytest.raises(IntegrityError):
        db_session.execute(text("DELETE FROM sessions WHERE id = :i"), {"i": live.id})


def test_sweeping_the_audio_keeps_the_question_and_its_words(db_session):
    # app/retention.py deletes media rows after MEDIA_RETENTION_DAYS; the question must survive.
    live = _live_session(db_session)
    asker = _person(db_session)
    media = _audio(db_session, asker)
    voice = _ask(db_session, live, asker, kind="voice", text=None, media_object_id=media.id)
    save_transcript(db_session, voice.id, text="what is dharma", source_language="en")

    db_session.execute(text("DELETE FROM media_objects WHERE id = :i"), {"i": media.id})

    db_session.expire_all()
    kept = get_question(db_session, voice.id)
    assert kept.media_object_id is None and kept.text == "what is dharma"


# --- the lifecycle, one guarded move at a time -------------------------------------------------


def test_a_new_question_is_received_and_not_yet_anything_else(db_session):
    live = _live_session(db_session)

    question = _ask(db_session, live)

    assert question.status == "received"
    assert question.queued_at is None and question.closed_at is None
    assert question.created_at is not None


def test_the_stages_persist_what_they_made_while_the_question_is_still_received(db_session):
    live = _live_session(db_session)
    voice = _ask(
        db_session,
        live,
        kind="voice",
        text=None,
        media_object_id=_audio(db_session, _person(db_session)).id,
        source_language=None,
    )

    assert save_transcript(db_session, voice.id, text="what is dharma", source_language="en")
    assert save_pivot(db_session, voice.id, pivot_text_en="What is dharma?")

    db_session.expire_all()
    row = get_question(db_session, voice.id)
    assert (row.text, row.source_language, row.pivot_text_en) == (
        "what is dharma",
        "en",
        "What is dharma?",
    )


def test_a_settled_question_is_not_written_to_by_a_late_stage(db_session):
    live = _live_session(db_session)
    question = _ask(db_session, live)
    block_question(db_session, question.id)

    assert not save_pivot(db_session, question.id, pivot_text_en="late")
    assert not queue_question(db_session, question.id, speaker_language="te", speaker_text="late")

    db_session.expire_all()
    row = get_question(db_session, question.id)
    assert row.status == "blocked" and row.pivot_text_en is None and row.queued_at is None


def test_queueing_records_the_speakers_text_and_when_it_was_queued(db_session):
    live = _live_session(db_session)
    question = _ask(db_session, live)

    assert queue_question(db_session, question.id, speaker_language="te", speaker_text="ధర్మం?")

    db_session.expire_all()
    row = get_question(db_session, question.id)
    assert row.status == "queued"
    assert (row.speaker_language, row.speaker_text) == ("te", "ధర్మం?")
    assert row.queued_at is not None and row.closed_at is None


@pytest.mark.parametrize(
    ("move", "expected"),
    [
        (hold_question, "held"),
        (block_question, "blocked"),
        (fail_question, "failed"),
        (withdraw_question, "withdrawn"),
    ],
)
def test_a_question_leaves_received_only_once_and_closes(db_session, move, expected):
    live = _live_session(db_session)
    question = _ask(db_session, live)

    assert move(db_session, question.id)
    assert not move(db_session, question.id)  # a retried job moves nothing

    db_session.expire_all()
    row = get_question(db_session, question.id)
    assert row.status == expected and row.closed_at is not None and row.queued_at is None


def test_a_queued_question_cannot_be_held_blocked_failed_or_withdrawn(db_session):
    live = _live_session(db_session)
    question = _ask(db_session, live)
    queue_question(db_session, question.id, speaker_language="te", speaker_text="t")

    for move in (hold_question, block_question, fail_question, withdraw_question):
        assert not move(db_session, question.id)

    assert _status(db_session, question.id) == "queued"


def test_answering_moves_a_queued_question_once(db_session):
    live = _live_session(db_session)
    question = _ask(db_session, live)
    queue_question(db_session, question.id, speaker_language="te", speaker_text="t")

    assert answer_question(db_session, question.id)
    db_session.expire_all()
    first = get_question(db_session, question.id)
    first_answered_at = first.answered_at
    assert first.status == "answered" and first.closed_at == first_answered_at

    assert not answer_question(db_session, question.id)  # already answered: moves nothing
    db_session.expire_all()
    assert get_question(db_session, question.id).answered_at == first_answered_at


def test_a_question_nobody_ruled_on_cannot_be_answered(db_session):
    live = _live_session(db_session)
    question = _ask(db_session, live)

    assert not answer_question(db_session, question.id)
    assert _status(db_session, question.id) == "received"


@pytest.mark.parametrize(
    ("from_status", "to_status"),
    [
        ("answered", "queued"),
        ("answered", "unanswered"),
        ("held", "queued"),
        ("blocked", "queued"),
        ("failed", "received"),
        ("queued", "received"),
        ("unanswered", "queued"),
    ],
)
def test_the_database_refuses_a_move_the_lifecycle_does_not_allow(
    db_session, from_status, to_status
):
    # A raw UPDATE, past the store functions: the trigger is what holds the rule.
    live = _live_session(db_session)
    question = _ask(db_session, live)
    if from_status in ("queued", "answered", "unanswered"):
        queue_question(db_session, question.id, speaker_language="te", speaker_text="t")
    if from_status == "answered":
        answer_question(db_session, question.id)
    elif from_status == "unanswered":
        end_satsang_questions(db_session, live.id)
    elif from_status == "held":
        hold_question(db_session, question.id)
    elif from_status == "blocked":
        block_question(db_session, question.id)
    elif from_status == "failed":
        fail_question(db_session, question.id)

    with pytest.raises(IntegrityError) as excinfo:
        db_session.execute(
            text("UPDATE questions SET status = :s WHERE id = :i"),
            {"s": to_status, "i": question.id},
        )

    assert "illegal question status transition" in str(excinfo.value.orig)


def test_ending_the_satsang_leaves_only_what_was_open_as_unanswered(db_session):
    live = _live_session(db_session)
    received = _ask(db_session, live)
    queued = _ask(db_session, live)
    queue_question(db_session, queued.id, speaker_language="te", speaker_text="t")
    answered = _ask(db_session, live)
    queue_question(db_session, answered.id, speaker_language="te", speaker_text="t")
    answer_question(db_session, answered.id)
    held = _ask(db_session, live)
    hold_question(db_session, held.id)

    changed = end_satsang_questions(db_session, live.id)

    assert changed == 2
    assert [_status(db_session, q.id) for q in (received, queued, answered, held)] == [
        "unanswered",
        "unanswered",
        "answered",
        "held",
    ]
    db_session.expire_all()
    assert get_question(db_session, queued.id).queued_at is not None
    assert get_question(db_session, received.id).queued_at is None


def test_ending_one_satsang_touches_no_other(db_session):
    live = _live_session(db_session)
    other = _ended_session(db_session)
    mine = _ask(db_session, live)
    theirs = _ask(db_session, other)

    end_satsang_questions(db_session, live.id)

    assert _status(db_session, mine.id) == "unanswered"
    assert _status(db_session, theirs.id) == "received"


# --- what the speaker and the asker may read ---------------------------------------------------


def test_the_speaker_is_shown_only_what_was_cleared_and_what_they_had_already_seen(db_session):
    live = _live_session(db_session)
    states = {}
    for name in (
        "received", "queued", "answered", "held", "blocked", "failed", "withdrawn",
        "unanswered_after_queued", "unanswered_never_queued",
    ):  # fmt: skip
        states[name] = _ask(db_session, live)
    q = states
    queue_question(db_session, q["queued"].id, speaker_language="te", speaker_text="t")
    queue_question(db_session, q["answered"].id, speaker_language="te", speaker_text="t")
    answer_question(db_session, q["answered"].id)
    hold_question(db_session, q["held"].id)
    block_question(db_session, q["blocked"].id)
    fail_question(db_session, q["failed"].id)
    withdraw_question(db_session, q["withdrawn"].id)
    queue_question(
        db_session, q["unanswered_after_queued"].id, speaker_language="te", speaker_text="t"
    )
    # Ending moves both open ones to unanswered; only the one that had been queued may be shown.
    end_satsang_questions(db_session, live.id)

    shown = {row.id for row in list_for_speaker(db_session, live.id)}

    assert shown == {
        q["queued"].id,  # now unanswered, but it had been queued
        q["answered"].id,
        q["unanswered_after_queued"].id,
    }


def test_the_speakers_list_can_resume_after_a_ticket(db_session):
    live = _live_session(db_session)
    made = [_ask(db_session, live) for _ in range(3)]
    for q in made:
        queue_question(db_session, q.id, speaker_language="te", speaker_text="t")

    later = list_for_speaker(db_session, live.id, after_ticket=made[0].ticket)

    assert [q.id for q in later] == [made[1].id, made[2].id]


def test_an_asker_reads_their_own_questions_and_nobody_elses(db_session):
    live = _live_session(db_session)
    me, someone = _person(db_session, "Me"), _person(db_session, "Someone")
    mine = _ask(db_session, live, me)
    _ask(db_session, live, someone)

    assert [q.id for q in list_for_asker(db_session, live.id, me.id)] == [mine.id]


def test_questions_ahead_counts_only_cleared_questions_with_an_earlier_ticket(db_session):
    live = _live_session(db_session)
    ahead_cleared, ahead_unchecked, mine, behind = (_ask(db_session, live) for _ in range(4))
    queue_question(db_session, ahead_cleared.id, speaker_language="te", speaker_text="t")
    queue_question(db_session, mine.id, speaker_language="te", speaker_text="t")
    queue_question(db_session, behind.id, speaker_language="te", speaker_text="t")

    assert questions_ahead(db_session, get_question(db_session, mine.id)) == 1
    assert questions_ahead(db_session, get_question(db_session, ahead_unchecked.id)) == 1


def test_the_counts_a_limit_needs(db_session):
    live = _live_session(db_session)
    asker = _person(db_session)
    first = _ask(db_session, live, asker)
    hold_question(db_session, first.id)
    _ask(db_session, live, asker)
    _ask(db_session, live)

    assert count_asked(db_session, live.id, asker.id) == 2
    assert count_open(db_session, live.id) == 2


def test_a_withdrawn_question_does_not_count_against_the_askers_limit(db_session):
    live = _live_session(db_session)
    asker = _person(db_session)
    taken_back = _ask(db_session, live, asker)
    withdraw_question(db_session, taken_back.id)
    _ask(db_session, live, asker)

    assert count_asked(db_session, live.id, asker.id) == 1


# --- the audit trail ---------------------------------------------------------------------------


def test_every_verdict_is_a_new_row_and_the_latest_is_the_current_one(db_session):
    live = _live_session(db_session)
    question = _ask(db_session, live)

    add_question_event(db_session, question.id, **_event(action="HOLD", label="C_PERSONAL"))
    add_question_event(db_session, question.id, **_event(action="ALLOW"))

    assert latest_question_event(db_session, question.id).action == "ALLOW"
    count = db_session.execute(text("SELECT count(*) FROM question_events")).scalar_one()
    assert count == 2


def test_a_system_event_carries_no_model_opinion(db_session):
    live = _live_session(db_session)
    question = _ask(db_session, live)

    with pytest.raises(IntegrityError) as excinfo:
        add_question_event(
            db_session,
            question.id,
            **_event(actor_kind="system", confidence=0.5, model_version=None),
        )

    assert _constraint(excinfo) == "ck_question_events_only_classifier_has_model_opinion"


def test_a_question_has_no_human_actor_because_nobody_reviews_it_yet(db_session):
    live = _live_session(db_session)
    question = _ask(db_session, live)

    with pytest.raises(IntegrityError) as excinfo:
        add_question_event(db_session, question.id, **_event(actor_kind="moderator"))

    assert _constraint(excinfo) == "ck_question_events_actor_kind"


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE question_events SET rationale = 'edited'",
        "DELETE FROM question_events",
        "TRUNCATE question_events",
    ],
)
def test_the_trail_cannot_be_edited_deleted_or_truncated(db_session, statement):
    live = _live_session(db_session)
    question = _ask(db_session, live)
    add_question_event(db_session, question.id, **_event())
    db_session.flush()

    with pytest.raises(IntegrityError) as excinfo:
        db_session.execute(text(statement))

    assert "append-only" in str(excinfo.value.orig)


def test_a_question_with_a_trail_cannot_be_deleted(db_session):
    live = _live_session(db_session)
    question = _ask(db_session, live)
    add_question_event(db_session, question.id, **_event())

    with pytest.raises(IntegrityError):
        db_session.execute(text("DELETE FROM questions WHERE id = :i"), {"i": question.id})

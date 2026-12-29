"""The `pranams`, `pranam_words` and `pranam_events` tables: what the DATABASE refuses on its own,
and the store's guarded moves. Decisions 71 to 80. Real Postgres, after `alembic upgrade head`."""

import threading
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db import pranams as store
from app.db.pranams import PranamAlreadyLive, PranamRequestUsed
from tests._pranams import announcement, circle, person, pranam, recording, waiting

STATUSES = ("received", "waiting", "shown", "declined", "removed", "withdrawn")
LEGAL = {
    ("received", "waiting"),
    ("received", "withdrawn"),
    ("waiting", "shown"),
    ("waiting", "declined"),
    ("waiting", "withdrawn"),
    ("shown", "removed"),
    ("shown", "withdrawn"),
    ("declined", "withdrawn"),
    ("removed", "withdrawn"),
}


def _one(db):
    """One member, one announcement in one circle."""
    who = person(db)
    [message] = announcement(db, circle(db, who))
    return who, message


def _in_state(db, message, status: str, moderator):
    """A pranam brought to `status` by the store's own moves."""
    row = pranam(db, message)
    if status not in ("received", "withdrawn"):
        store.finish_checking(db, row.id)
    if status in ("shown", "removed"):
        assert store.approve(db, row.id, moderator_id=moderator.id, show_words=False)
    if status == "removed":
        assert store.remove(db, row.id, moderator_id=moderator.id, reason="hurtful")
    if status == "declined":
        assert store.decline(db, row.id, moderator_id=moderator.id, reason="unclear")
    if status == "withdrawn":
        assert store.withdraw(db, row.id)
    db.commit()
    db.refresh(row)
    assert row.status == status
    return row


def _refused(db, sql: str, **params) -> str:
    """The database's own refusal of a raw statement, as text."""
    with pytest.raises(DBAPIError) as caught:
        db.execute(text(sql), params)
        db.commit()
    db.rollback()
    return str(caught.value.orig)


# --- what a new row is ------------------------------------------------------------------------


def test_a_new_pranam_is_received_and_decided_by_nobody(db_session):
    who, message = _one(db_session)
    row = pranam(db_session, message, who)
    assert (row.status, row.show_words, row.decided_by, row.decided_at) == (
        "received",
        False,
        None,
        None,
    )
    assert row.message_id == message.id and row.created_at is not None


def test_a_pranam_cannot_be_born_anything_but_received(db_session):
    who, message = _one(db_session)
    moderator = person(db_session, "Mod", "moderator")
    why = _refused(
        db_session,
        "INSERT INTO pranams (id, message_id, author_id, client_request_id, duration_ms, status, "
        "decided_by, decided_at) VALUES (:id, :m, :a, :r, 4000, 'shown', :mod, now())",
        id=uuid.uuid4(),
        m=message.id,
        a=who.id,
        r=uuid.uuid4(),
        mod=moderator.id,
    )
    assert "starts as received" in why


@pytest.mark.parametrize("duration_ms", [999, 15_001])
def test_the_database_holds_the_length_too(db_session, duration_ms):
    who, message = _one(db_session)
    with pytest.raises(IntegrityError):
        pranam(db_session, message, who, duration_ms=duration_ms)
    db_session.rollback()


# --- one live pranam, one request id ------------------------------------------------------------


def test_one_live_pranam_per_person_per_announcement(db_session):
    who, message = _one(db_session)
    first = pranam(db_session, message, who)
    with pytest.raises(PranamAlreadyLive):
        pranam(db_session, message, who)
    assert store.withdraw(db_session, first.id)
    db_session.commit()
    assert pranam(db_session, message, who).id != first.id


def test_the_one_live_rule_holds_across_the_copies(db_session):
    who = person(db_session)
    east, west = circle(db_session, who), circle(db_session, who)
    copies = announcement(db_session, east, west)
    first_copy, second_copy = sorted(copies, key=lambda m: m.id)  # "first" is by id
    filed = pranam(db_session, second_copy, who)
    assert filed.message_id == first_copy.id, "filed under the announcement's first copy"
    with pytest.raises(PranamAlreadyLive):
        pranam(db_session, first_copy, who)


def test_the_database_refuses_a_pranam_filed_under_a_later_copy(db_session):
    who = person(db_session)
    copies = announcement(db_session, circle(db_session, who), circle(db_session, who))
    _, second_copy = sorted(copies, key=lambda m: m.id)
    why = _refused(
        db_session,
        "INSERT INTO pranams (id, message_id, author_id, client_request_id, duration_ms) "
        "VALUES (:id, :m, :a, :r, 4000)",
        id=uuid.uuid4(),
        m=second_copy.id,
        a=who.id,
        r=uuid.uuid4(),
    )
    assert "first copy" in why


def test_the_same_text_published_again_is_another_announcement(db_session):
    who = person(db_session)
    mine = circle(db_session, who)
    office = person(db_session, "Office", "admin")
    [monday] = announcement(db_session, mine, author=office)
    [friday] = announcement(db_session, mine, author=office)
    pranam(db_session, monday, who)
    assert pranam(db_session, friday, who).message_id == friday.id


def test_a_request_id_is_used_once_by_each_author(db_session):
    who, message = _one(db_session)
    request_id = uuid.uuid4()
    first = pranam(db_session, message, who, client_request_id=request_id)
    store.withdraw(db_session, first.id)
    db_session.commit()
    with pytest.raises(PranamRequestUsed):
        pranam(db_session, message, who, client_request_id=request_id)
    db_session.rollback()
    assert store.find_by_request(db_session, who.id, request_id).id == first.id
    pranam(db_session, message, client_request_id=request_id)  # another person's own


# --- the legal moves, and D2 --------------------------------------------------------------------


@pytest.mark.parametrize("before", STATUSES)
def test_only_the_legal_moves_are_possible(db_session, before):
    _, message = _one(db_session)
    moderator = person(db_session, "Mod", "moderator")
    row = _in_state(db_session, message, before, moderator)
    for after in STATUSES:
        if after == before:
            continue
        savepoint = db_session.begin_nested()
        try:
            # A decider is supplied, so what refuses here is the move and nothing else.
            db_session.execute(
                text(
                    "UPDATE pranams SET status = :s, "
                    "decided_by = CASE WHEN :s IN ('received', 'waiting') THEN NULL "
                    "ELSE CAST(:m AS uuid) END, "
                    "decided_at = CASE WHEN :s IN ('received', 'waiting') THEN NULL ELSE now() END "
                    "WHERE id = :id"
                ),
                {"s": after, "m": moderator.id, "id": row.id},
            )
            moved = True
        except DBAPIError:
            moved = False
        savepoint.rollback()
        assert moved == ((before, after) in LEGAL), f"{before} -> {after}"


def test_shown_without_a_person_is_impossible_even_by_hand(db_session):
    _, message = _one(db_session)
    row = waiting(db_session, message)
    why = _refused(db_session, "UPDATE pranams SET status = 'shown' WHERE id = :id", id=row.id)
    assert "ck_pranams_decided_needs_a_person" in why


def test_a_pranam_still_being_checked_cannot_be_shown_even_with_a_person(db_session):
    _, message = _one(db_session)
    moderator = person(db_session, "Mod", "moderator")
    row = pranam(db_session, message)
    why = _refused(
        db_session,
        "UPDATE pranams SET status = 'shown', decided_by = :m, decided_at = now() WHERE id = :id",
        m=moderator.id,
        id=row.id,
    )
    assert "illegal pranam status transition" in why


# --- the store's guarded moves ------------------------------------------------------------------


def _events(db, row):
    return [(e.actor_kind, e.what, e.actor_id, e.reason) for e in store.events_of(db, row.id)]


def test_the_first_moderator_wins_and_the_second_changes_nothing(db_session):
    _, message = _one(db_session)
    one, two = person(db_session, "A", "moderator"), person(db_session, "B", "admin")
    row = waiting(db_session, message)
    assert store.approve(db_session, row.id, moderator_id=one.id, show_words=True)
    assert not store.approve(db_session, row.id, moderator_id=two.id, show_words=False)
    assert not store.decline(db_session, row.id, moderator_id=two.id, reason="unclear")
    db_session.commit()
    db_session.refresh(row)
    assert (row.status, row.decided_by, row.show_words) == ("shown", one.id, True)
    assert _events(db_session, row) == [("moderator", "approved", one.id, None)]


def test_each_decision_writes_who_what_and_why(db_session):
    _, message = _one(db_session)
    moderator = person(db_session, "Mod", "moderator")
    row = waiting(db_session, message)
    store.approve(db_session, row.id, moderator_id=moderator.id, show_words=False)
    store.remove(db_session, row.id, moderator_id=moderator.id, reason="private_details")
    assert _events(db_session, row) == [
        ("moderator", "approved", moderator.id, None),
        ("moderator", "removed", moderator.id, "private_details"),
    ]


def test_a_move_and_its_event_are_one_transaction(db_session):
    _, message = _one(db_session)
    moderator = person(db_session, "Mod", "moderator")
    row = waiting(db_session, message)
    assert store.decline(db_session, row.id, moderator_id=moderator.id, reason="other")
    db_session.rollback()
    db_session.refresh(row)
    assert row.status == "waiting" and _events(db_session, row) == []


@pytest.mark.parametrize("before", [s for s in STATUSES if s != "withdrawn"])
def test_the_author_can_take_it_back_from_any_state(db_session, before):
    _, message = _one(db_session)
    row = _in_state(db_session, message, before, person(db_session, "Mod", "moderator"))
    assert store.withdraw(db_session, row.id)
    assert not store.withdraw(db_session, row.id), "a second time moves nothing"
    db_session.commit()
    db_session.refresh(row)
    assert row.status == "withdrawn"


def test_stage_results_are_saved_only_while_it_is_being_checked(db_session):
    _, message = _one(db_session)
    row = pranam(db_session, message)
    assert store.save_transcript(db_session, row.id, transcript="నమస్కారం", source_language="te")
    assert store.save_pivot(db_session, row.id, pivot_text_en="Salutations")
    assert store.finish_checking(db_session, row.id)
    assert not store.finish_checking(db_session, row.id)
    assert not store.save_transcript(db_session, row.id, transcript="x", source_language="te")
    assert not store.save_pivot(db_session, row.id, pivot_text_en="x")
    db_session.commit()
    db_session.refresh(row)
    assert (row.status, row.transcript, row.pivot_text_en) == ("waiting", "నమస్కారం", "Salutations")


def test_the_words_are_one_row_a_language(db_session):
    _, message = _one(db_session)
    row = waiting(db_session, message)
    store.save_word(db_session, row.id, "te", "ఒకటి")
    store.save_word(db_session, row.id, "hi", "एक")
    store.save_word(db_session, row.id, "te", "రెండు")  # a render run twice writes, never adds
    db_session.commit()
    assert store.words_of(db_session, row.id) == {"te": "రెండు", "hi": "एक"}


# --- the trail, and who the database keeps ------------------------------------------------------


def test_the_events_cannot_be_changed_or_deleted(db_session):
    _, message = _one(db_session)
    row = waiting(db_session, message)
    store.add_note(db_session, row.id, "not checked by the computer")
    db_session.commit()
    for sql in (
        "UPDATE pranam_events SET note = 'x' WHERE pranam_id = :id",
        "DELETE FROM pranam_events WHERE pranam_id = :id",
    ):
        assert "append-only" in _refused(db_session, sql, id=row.id)
    assert "append-only" in _refused(db_session, "TRUNCATE pranam_events")
    assert len(store.events_of(db_session, row.id)) == 1


def test_a_swept_recording_leaves_the_row(db_session):
    _, message = _one(db_session)
    who = person(db_session)
    media = recording(db_session, who)
    row = pranam(db_session, message, who, media_object_id=media.id)
    db_session.delete(media)
    db_session.commit()
    db_session.refresh(row)
    assert row.media_object_id is None and row.status == "received"


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM users WHERE id = :author",
        "DELETE FROM users WHERE id = :moderator",
        "DELETE FROM messages WHERE id = :message",
    ],
)
def test_nothing_a_pranam_points_at_can_be_deleted_from_under_it(db_session, sql):
    _, message = _one(db_session)
    moderator = person(db_session, "Mod", "moderator")
    row = waiting(db_session, message)
    assert store.approve(db_session, row.id, moderator_id=moderator.id, show_words=False)
    db_session.commit()
    why = _refused(
        db_session, sql, author=row.author_id, moderator=moderator.id, message=message.id
    )
    assert "foreign key" in why


def test_two_moderators_at_the_same_moment(db_session, engine):
    _, message = _one(db_session)
    one, two = person(db_session, "A", "moderator"), person(db_session, "B", "admin")
    row = waiting(db_session, message)
    row_id, first_id, second_id = row.id, one.id, two.id
    db_session.commit()
    answer = []
    with Session(engine) as first, Session(engine) as second:
        assert store.approve(first, row_id, moderator_id=first_id, show_words=False)

        def decline():
            answer.append(store.decline(second, row_id, moderator_id=second_id, reason="other"))
            second.commit()

        other = threading.Thread(target=decline, daemon=True)
        other.start()
        other.join(timeout=1)
        assert other.is_alive(), "the second waits for the first to finish"
        first.commit()
        other.join(timeout=10)
    assert answer == [False]
    db_session.expire_all()
    assert store.get_pranam(db_session, row_id).status == "shown"
    assert [e.what for e in store.events_of(db_session, row_id)] == ["approved"]

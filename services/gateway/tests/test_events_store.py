"""The calendar's tables and store (app/db/events.py), against a real database.

The rules are the contract's (contracts/chat/events.py): a change to a published event returns it to
draft, nothing but cancelling is possible once the reminder has gone out, an event people have seen
is cancelled and never deleted, and a new reminder sentence throws the old renderings away.
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta

import pytest
from contracts.chat.events import IST, default_reminder_due_at
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db import events as store
from app.db.events import Event, EventDelivery, EventText
from app.db.models import Circle, Membership
from app.db.models import User as DbUser

DAY = date(2027, 1, 14)
NOW = datetime(2027, 1, 10, 4, 0, tzinfo=UTC)
SENTENCE = "Tomorrow is Sankranti. Please join the prayer at six in the evening."


def _user(db, name="Admin", role="admin") -> DbUser:
    user = DbUser(name=name, preferred_language="te", role=role)
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def admin(db_session):
    return _user(db_session)


def _circle(db, creator, members=()) -> Circle:
    circle = Circle(name="Temple", created_by=creator.id)
    db.add(circle)
    db.flush()
    for user in members:
        db.add(Membership(circle_id=circle.id, user_id=user.id, role="member"))
    db.commit()
    return circle


def _make(db, admin, **over) -> Event:
    fields = {
        "created_by": admin.id,
        "date": DAY,
        "start_time": time(18, 0),
        "titles": {"en": "Sankranti", "te": "సంక్రాంతి"},
        "place": "Main hall",
        "circle_id": None,
        "reminder_text": SENTENCE,
        "now": NOW,
    }
    event = store.create_event(db, **{**fields, **over})
    db.commit()
    return event


def _give_audio(db, admin, event, language):
    from app.db.models import MediaObject

    media = MediaObject(
        author_id=admin.id,
        format="wav_pcm16",
        sha256_hex=uuid.uuid4().hex,
        size_bytes=1,
        duration_ms=1,
    )
    db.add(media)
    db.flush()
    row = store.texts(db, event.id)[language]
    row.text, row.audio_media_object_id = f"[{language}]", media.id
    db.commit()
    return media.id


def _published(db, admin, **over) -> Event:
    event = _make(db, admin, **over)
    store.publish(db, event, accept_missing_audio=True, now=NOW)
    db.commit()
    return event


def _count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def test_a_new_event_is_a_draft_with_a_text_row_per_language(db_session, admin):
    event = _make(db_session, admin)
    assert (event.status, event.text_version) == ("draft", 1)
    assert event.reminder_due_at == default_reminder_due_at(DAY)
    rows = store.texts(db_session, event.id)
    assert set(rows) == {"en", "te", "hi"}
    assert (rows["en"].title, rows["en"].text, rows["en"].degraded_reason) == (
        "Sankranti",
        SENTENCE,
        "text_only",
    )
    assert rows["te"].title == "సంక్రాంతి" and rows["te"].text is None and rows["hi"].title is None
    assert store.missing_audio(db_session, event.id) == ["te", "hi"]


def test_a_reminder_after_the_events_day_is_refused(db_session, admin):
    with pytest.raises(store.ReminderAfterEvent):
        _make(db_session, admin, reminder_due_at=datetime(2027, 1, 15, 0, 0, tzinfo=IST))
    assert _count(db_session, Event) == 0


def test_publishing_without_audio_needs_saying_so(db_session, admin):
    event = _make(db_session, admin)
    _give_audio(db_session, admin, event, "te")
    with pytest.raises(store.AudioMissing) as refused:
        store.publish(db_session, event, accept_missing_audio=False, now=NOW)
    assert refused.value.languages == ["hi"] and event.status == "draft"
    store.publish(db_session, event, accept_missing_audio=True, now=NOW)
    assert (event.status, event.published_at) == ("published", NOW)
    store.publish(db_session, event, accept_missing_audio=False, now=NOW + timedelta(hours=1))
    assert event.published_at == NOW, "publishing twice changes nothing"


def test_a_change_returns_a_published_event_to_draft_and_a_non_change_does_not(db_session, admin):
    event = _published(db_session, admin)
    assert store.update_event(db_session, event, {"place": "Main hall"}, now=NOW) is False
    assert event.status == "published"
    assert store.update_event(db_session, event, {"place": "New hall"}, now=NOW) is False
    assert (event.status, event.text_version) == ("draft", 1)


def test_a_new_sentence_throws_the_old_renderings_away(db_session, admin):
    event = _make(db_session, admin)
    _give_audio(db_session, admin, event, "te")
    needs = store.update_event(db_session, event, {"reminder_text": "Come at seven."}, now=NOW)
    db_session.commit()
    assert needs is True and event.text_version == 2
    rows = store.texts(db_session, event.id)
    assert rows["en"].text == "Come at seven."
    assert (rows["te"].text, rows["te"].audio_media_object_id) == (None, None)
    assert rows["te"].title == "సంక్రాంతి", "a typed title is not part of the sentence"


def test_titles_change_one_language_at_a_time(db_session, admin):
    event = _make(db_session, admin)
    store.update_event(db_session, event, {"titles": {"te": None, "hi": "संक्रांति"}}, now=NOW)
    db_session.commit()
    titles = {code: row.title for code, row in store.texts(db_session, event.id).items()}
    assert titles == {"en": "Sankranti", "te": None, "hi": "संक्रांति"}


def test_a_default_reminder_time_follows_the_date_and_a_chosen_one_stays(db_session, admin):
    followed = _make(db_session, admin)
    store.update_event(db_session, followed, {"date": date(2027, 1, 20)}, now=NOW)
    assert followed.reminder_due_at == default_reminder_due_at(date(2027, 1, 20))
    chosen = datetime(2027, 1, 12, 9, 0, tzinfo=IST)
    kept = _make(db_session, admin, reminder_due_at=chosen)
    store.update_event(db_session, kept, {"date": date(2027, 1, 20)}, now=NOW)
    assert kept.reminder_due_at == chosen
    store.update_event(db_session, kept, {"reminder_due_at": None}, now=NOW)
    assert kept.reminder_due_at == default_reminder_due_at(date(2027, 1, 20))


def test_once_the_reminder_has_gone_out_only_cancelling_is_left(db_session, admin):
    event = _published(db_session, admin)
    event.reminded_at = NOW
    db_session.commit()
    for attempt in (
        lambda: store.update_event(db_session, event, {"place": "x"}, now=NOW),
        lambda: store.delete_draft(db_session, event),
    ):
        with pytest.raises(store.NotChangeable):
            attempt()
    store.cancel(db_session, event)
    assert event.status == "cancelled"


def test_a_cancelled_event_takes_no_change_and_no_publish(db_session, admin):
    event = _published(db_session, admin)
    store.cancel(db_session, event)
    store.cancel(db_session, event)
    with pytest.raises(store.NotChangeable):
        store.update_event(db_session, event, {"place": "x"}, now=NOW)
    with pytest.raises(store.NotChangeable):
        store.publish(db_session, event, accept_missing_audio=True, now=NOW)


def test_only_a_never_published_draft_is_deleted(db_session, admin):
    never = _make(db_session, admin)
    with pytest.raises(store.NotChangeable):
        store.cancel(db_session, never)
    store.delete_draft(db_session, never)
    db_session.commit()
    assert _count(db_session, Event) == 0 and _count(db_session, EventText) == 0
    seen = _published(db_session, admin)
    store.update_event(db_session, seen, {"place": "x"}, now=NOW)
    with pytest.raises(store.NotChangeable):
        store.delete_draft(db_session, seen)


def test_a_reader_sees_published_and_cancelled_events_for_them(db_session, admin):
    member, outsider = _user(db_session, "M", "elder"), _user(db_session, "O", "elder")
    circle = _circle(db_session, admin, members=[member])
    for_all = _published(db_session, admin, date=date(2027, 1, 13), titles={"en": "Bhogi"})
    for_circle = _published(db_session, admin, circle_id=circle.id)
    _make(db_session, admin, titles={"en": "Still a draft"})
    cancelled = _published(db_session, admin, start_time=None, titles={"en": "Off"})
    store.cancel(db_session, cancelled)
    db_session.commit()

    def seen(user):
        return [e.id for e in store.visible_events(db_session, user.id, date(2027, 1, 13), DAY)]

    assert seen(member) == [for_all.id, cancelled.id, for_circle.id], "by date, all-day first"
    assert seen(outsider) == [for_all.id, cancelled.id]
    admin_ids = [e.id for e in store.list_events(db_session, date(2027, 1, 13), DAY)]
    assert len(admin_ids) == 4


# --- what the database itself holds ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "field", "value"),
    [(Event, "status", "sent"), (EventText, "language", "ta"), (EventDelivery, "status", "read")],
)
def test_the_database_refuses_an_unknown_word(db_session, admin, model, field, value):
    event = _make(db_session, admin)
    if model is Event:
        event.status = value
    elif model is EventText:
        db_session.add(EventText(event_id=event.id, language=value))
    else:
        db_session.add(EventDelivery(event_id=event.id, user_id=admin.id, status=value))
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_a_person_is_delivered_an_event_once(db_session, admin):
    event = _make(db_session, admin)
    db_session.add(EventDelivery(event_id=event.id, user_id=admin.id))
    db_session.commit()
    db_session.add(EventDelivery(event_id=event.id, user_id=admin.id))
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_deleting_a_circle_or_a_reader_takes_what_belongs_to_them(db_session, admin):
    reader = _user(db_session, "R", "elder")
    circle = _circle(db_session, admin)
    for_circle = _make(db_session, admin, circle_id=circle.id)
    everyone = _make(db_session, admin)
    gone = for_circle.id  # read before the cascade takes the row
    db_session.add(EventDelivery(event_id=everyone.id, user_id=reader.id))
    db_session.commit()
    db_session.delete(reader)
    db_session.delete(db_session.get(Circle, circle.id))
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(Event, gone) is None
    assert _count(db_session, EventDelivery) == 0 and _count(db_session, Event) == 1


def test_an_admin_with_events_cannot_be_deleted(db_session, admin):
    _make(db_session, admin)
    db_session.delete(admin)
    with pytest.raises(IntegrityError):
        db_session.commit()

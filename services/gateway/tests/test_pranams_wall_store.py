"""The wall's query, and the 30-day voice rule meeting it (decision 79: app/retention.py is not
changed). Who may hear whom is decision 76. Real Postgres."""

from datetime import UTC, datetime, timedelta

from app.db import pranams as store
from app.media_storage import get_media_storage
from app.retention import sweep_expired_media
from tests._pranams import announcement, circle, person, waiting


def _show(db, row, moderator):
    assert store.approve(db, row.id, moderator_id=moderator.id, show_words=False)
    db.commit()
    db.refresh(row)
    return row


def _wall(db, message, reader, circles, **page):
    ids = [c.id for c in circles]
    key = store.announcement_id(db, message.id)
    rows = store.list_wall(db, key, reader_id=reader.id, circle_ids=ids, **page)
    return [row.id for row, _shown_at in rows]


def test_only_shown_ones_the_last_approved_first(db_session):
    one, two, three = (person(db_session) for _ in range(3))
    mod = person(db_session, "Mod", "moderator")
    home = circle(db_session, one, two, three)
    [message] = announcement(db_session, home)
    first, second, third = (waiting(db_session, message, who) for who in (one, two, three))
    _show(db_session, second, mod)
    _show(db_session, first, mod)

    assert _wall(db_session, message, one, [home], limit=20) == [first.id, second.id]
    assert _wall(db_session, message, one, [home], limit=20, before=first.id) == [second.id]
    assert third.id not in _wall(db_session, message, one, [home], limit=20)


def test_a_voice_is_heard_by_those_who_share_a_circle_that_got_it(db_session):
    east_only, west_only, both = (person(db_session) for _ in range(3))
    mod = person(db_session, "Mod", "moderator")
    east, west = circle(db_session, east_only, both), circle(db_session, west_only, both)
    message, _ = announcement(db_session, east, west)
    from_east = _show(db_session, waiting(db_session, message, east_only), mod)
    from_west = _show(db_session, waiting(db_session, message, west_only), mod)

    circles = [east, west]
    assert _wall(db_session, message, east_only, circles, limit=20) == [from_east.id]
    assert _wall(db_session, message, west_only, circles, limit=20) == [from_west.id]
    assert set(_wall(db_session, message, both, circles, limit=20)) == {from_east.id, from_west.id}


def test_a_swept_recording_takes_its_tile_off_the_wall(db_session):
    who = person(db_session)
    mod = person(db_session, "Mod", "moderator")
    home = circle(db_session, who)
    [message] = announcement(db_session, home)
    row = _show(db_session, waiting(db_session, message, who), mod)
    media_id = str(row.media_object_id)
    get_media_storage().put(media_id, b"pretend-audio-bytes")
    assert _wall(db_session, message, who, [home], limit=20) == [row.id]
    db_session.commit()

    later = datetime.now(UTC) + timedelta(days=31)
    assert media_id in sweep_expired_media(retention_days=30, now=later)

    db_session.expire_all()
    kept = store.get_pranam(db_session, row.id)
    assert (kept.status, kept.media_object_id) == ("shown", None), "the row and the trail stay"
    assert get_media_storage().get(media_id) is None
    assert _wall(db_session, message, who, [home], limit=20) == []

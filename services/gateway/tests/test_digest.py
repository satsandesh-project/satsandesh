"""GET /admin/digest: which rows make a week, in which zone, in which language; the route."""

# pytest fixtures imported from test_pipeline look like redefinitions to ruff.

import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app import digest
from app.db.models import (
    Circle,
    Message,
    MessageRendering,
    Thought,
    ThoughtRendering,
)
from app.tokens import issue_token
from tests.test_pipeline import _user

IST = ZoneInfo("Asia/Kolkata")
MONDAY = date(2026, 12, 14)  # week 2026-W51
TELUGU = "సత్సంగం ఆదివారం సాయంత్రం"


def _circle(db_session, admin, kind="announcement"):
    row = Circle(name=f"{kind} circle", kind=kind, created_by=admin.id)
    db_session.add(row)
    db_session.flush()
    return row


def _message(db_session, author, circle, text, when, *, status="delivered", source_lang=None):
    row = Message(
        client_msg_id=uuid.uuid4(),
        author_id=author.id,
        target_type="circle",
        target_circle_id=circle.id,
        conversation_id=circle.id,  # a circle message's conversation is its circle
        kind="text",
        text=text,
        source_lang=source_lang,
        status=status,
        created_at=when,
    )
    db_session.add(row)
    db_session.flush()
    return row


def _local(day: date, hour: int, minute: int = 0, zone=IST) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)


def _thought(db_session, admin, day, text, *, status="published", language="en"):
    row = Thought(date=day, text=text, source_language=language, status=status, created_by=admin.id)
    db_session.add(row)
    db_session.flush()
    return row


def _content(db_session, language="en", zone=IST, monday=MONDAY):
    return digest.build_content(db_session, monday=monday, language=language, zone=zone)


@pytest.fixture
def admin(db_session):
    return _user(db_session, "Admin", language="en", role="admin")


# --- which week, in which zone ---------------------------------------------------------------
def test_week_labels_and_mondays():
    assert digest.week_start("2026-W51") == date(2026, 12, 14)
    assert digest.week_label(date(2026, 12, 14)) == "2026-W51"
    assert digest.week_start("2020-W53") == date(2020, 12, 28)  # 2020 has a week 53
    with pytest.raises(ValueError):
        digest.week_start("2025-W53")  # 2025 has none


def test_the_week_runs_monday_to_sunday_in_the_admins_zone(db_session, admin):
    circle = _circle(db_session, admin)
    _message(db_session, admin, circle, "before", _local(MONDAY, 0, 0) - timedelta(minutes=1))
    _message(db_session, admin, circle, "first minute", _local(MONDAY, 0, 0))
    _message(db_session, admin, circle, "last minute", _local(MONDAY + timedelta(days=6), 23, 59))
    _message(db_session, admin, circle, "after", _local(MONDAY + timedelta(days=7), 0, 0))

    got = [item.text for item in _content(db_session).announcements]

    assert got == ["first minute", "last minute"]


def test_another_zone_moves_the_edges(db_session, admin):
    circle = _circle(db_session, admin)
    # 00:30 Monday in India is still Sunday evening in New York: the previous week there.
    _message(db_session, admin, circle, "early", _local(MONDAY, 0, 30))
    new_york = ZoneInfo("America/New_York")

    in_india = _content(db_session, zone=IST).announcements
    in_new_york = _content(db_session, zone=new_york).announcements
    in_new_york_last_week = _content(
        db_session, zone=new_york, monday=MONDAY - timedelta(days=7)
    ).announcements

    assert [i.text for i in in_india] == ["early"]
    assert in_new_york == []
    assert [i.text for i in in_new_york_last_week] == ["early"]
    assert in_india[0].when.utcoffset() == timedelta(hours=5, minutes=30)


def test_a_daylight_saving_week_is_still_seven_local_days(db_session, admin):
    new_york = ZoneInfo("America/New_York")
    start, end = digest._bounds(date(2026, 3, 2), new_york)  # the clocks go forward on 8 March

    assert end - start == timedelta(days=7) - timedelta(hours=1)


def test_an_unknown_zone_falls_back_to_india(db_session, admin):
    admin.timezone = "Not/AZone"

    assert digest.zone_of(admin).key == "Asia/Kolkata"
    admin.timezone = None
    assert digest.zone_of(admin).key == "Asia/Kolkata"


# --- announcements ---------------------------------------------------------------------------
def test_only_announcements_that_went_out_are_printed(db_session, admin):
    notices, chat = _circle(db_session, admin), _circle(db_session, admin, "group")
    when = _local(MONDAY, 10)
    _message(db_session, admin, notices, "sent", when, status="sent")
    _message(db_session, admin, notices, "delivered", when + timedelta(minutes=1))
    _message(db_session, admin, notices, "held", when, status="held")
    _message(db_session, admin, notices, "blocked", when, status="blocked")
    _message(db_session, admin, chat, "in a group", when)
    deleted = _message(db_session, admin, notices, "deleted", when)
    deleted.deleted_at = when

    assert [i.text for i in _content(db_session).announcements] == ["sent", "delivered"]


def test_one_announcement_to_several_circles_prints_once(db_session, admin):
    when = _local(MONDAY, 10)
    for _ in range(3):
        _message(db_session, admin, _circle(db_session, admin), "Satsang at six", when)
    _message(
        db_session, admin, _circle(db_session, admin), "Satsang at six", when + timedelta(days=2)
    )

    got = _content(db_session).announcements

    assert [i.text for i in got] == ["Satsang at six", "Satsang at six"]  # two days, two prints


def test_each_language_gets_its_own_rendering_or_the_original_marked(db_session, admin):
    circle = _circle(db_session, admin)
    message = _message(db_session, admin, circle, "Satsang at six", _local(MONDAY, 10))
    db_session.add(MessageRendering(message_id=message.id, language="te", text=TELUGU))
    db_session.flush()

    telugu = _content(db_session, "te").announcements[0]
    hindi = _content(db_session, "hi").announcements[0]
    english = _content(db_session, "en").announcements[0]

    assert (telugu.text, telugu.language, telugu.translated) == (TELUGU, "te", True)
    assert (hindi.text, hindi.language, hindi.translated) == ("Satsang at six", "en", False)
    assert (english.text, english.translated) == ("Satsang at six", True)  # written in English


def test_the_original_language_is_the_declared_one_then_the_authors(db_session, admin):
    circle = _circle(db_session, admin)
    _message(db_session, admin, circle, "A", _local(MONDAY, 9), source_lang="hi-IN")
    _message(db_session, admin, circle, "B", _local(MONDAY, 10))  # none declared: the admin's: en

    first, second = _content(db_session, "hi").announcements

    assert (first.language, first.translated) == ("hi", True)
    assert (second.language, second.translated) == ("en", False)


# --- thoughts --------------------------------------------------------------------------------
def test_only_published_thoughts_dated_in_the_week_are_printed(db_session, admin):
    _thought(db_session, admin, MONDAY - timedelta(days=1), "last week")
    _thought(db_session, admin, MONDAY, "monday")
    _thought(db_session, admin, MONDAY + timedelta(days=1), "draft", status="draft")
    _thought(db_session, admin, MONDAY + timedelta(days=6), "sunday")
    _thought(db_session, admin, MONDAY + timedelta(days=7), "next week")

    assert [i.text for i in _content(db_session).thoughts] == ["monday", "sunday"]


def test_a_thought_prints_in_the_chosen_language(db_session, admin):
    thought = _thought(db_session, admin, MONDAY, "Be kind.")
    db_session.add(ThoughtRendering(thought_id=thought.id, language="te", text=TELUGU))
    db_session.flush()

    telugu = _content(db_session, "te").thoughts[0]
    hindi = _content(db_session, "hi").thoughts[0]

    assert (telugu.text, telugu.translated) == (TELUGU, True)
    assert (hindi.text, hindi.language, hindi.translated) == ("Be kind.", "en", False)


def test_an_empty_week_has_nothing_in_it(db_session, admin):
    got = _content(db_session)

    assert got.announcements == [] and got.thoughts == []
    assert (got.week, got.week_end) == ("2026-W51", date(2026, 12, 20))


# --- the route -------------------------------------------------------------------------------
def _get(client, user, query=""):
    return client.get(
        f"/admin/digest{query}", headers={"Authorization": f"Bearer {issue_token(user.id)}"}
    )


def test_an_admin_downloads_the_weeks_pdf(client, db_session, admin):
    circle = _circle(db_session, admin)
    message = _message(db_session, admin, circle, "Satsang at six", _local(MONDAY, 10))
    db_session.add(MessageRendering(message_id=message.id, language="te", text=TELUGU))
    _thought(db_session, admin, MONDAY, "Be kind.")
    db_session.commit()

    resp = _get(client, admin, "?week=2026-W51&language=te")

    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf"
    assert "satsandesh-digest-2026-W51-te.pdf" in resp.headers["content-disposition"]
    assert resp.content.startswith(b"%PDF-") and b"NotoSansTelugu" in resp.content


def test_an_empty_week_is_a_pdf_not_an_error(client, db_session, admin):
    db_session.commit()

    resp = _get(client, admin, "?week=2026-W20&language=hi")

    assert resp.status_code == 200
    assert resp.content.startswith(b"%PDF-")


def test_the_current_week_is_the_default(client, db_session, admin):
    db_session.commit()
    iso = datetime.now(IST).isocalendar()

    resp = _get(client, admin)

    assert (
        f"satsandesh-digest-{iso.year}-W{iso.week:02d}-te.pdf"
        in resp.headers["content-disposition"]
    )


def test_asking_twice_gives_the_same_file_and_changes_nothing(client, db_session, admin):
    circle = _circle(db_session, admin)
    _message(db_session, admin, circle, "Satsang at six", _local(MONDAY, 10))
    db_session.commit()
    counts = lambda: (
        db_session.scalar(select(func.count()).select_from(Message)),
        db_session.scalar(select(func.count()).select_from(MessageRendering)),
    )
    before = counts()

    first = _get(client, admin, "?week=2026-W51&language=en")
    second = _get(client, admin, "?week=2026-W51&language=en")

    assert first.content == second.content
    assert counts() == before


@pytest.mark.parametrize(
    "query", ["?week=2026-51", "?week=2026-W00", "?week=2025-W53", "?language=fr"]
)
def test_a_malformed_week_or_language_is_refused(client, db_session, admin, query):
    db_session.commit()

    assert _get(client, admin, query).status_code == 422


def test_only_a_site_admin_with_a_signed_token_may_ask(client, db_session, admin):
    moderator = _user(db_session, "Mod", role="moderator")
    elder = _user(db_session, "Elder")
    db_session.commit()

    assert _get(client, moderator).status_code == 403
    assert _get(client, elder).status_code == 403
    assert (
        client.get("/admin/digest", headers={"Authorization": f"Bearer {admin.id}"}).status_code
        == 401
    )
    assert client.get("/admin/digest").status_code in (401, 403)

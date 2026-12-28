"""The calendar's routes (app/events.py), against a real database.

The rules are contracts/chat/events.py's. Audio is planted as media objects: how it is made is
tests/test_events_render.py's subject, and nothing here calls a render service.
"""

import hashlib
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from contracts.chat.events import IST
from sqlalchemy import event as sa_event
from sqlalchemy import select

from app import events
from app.db import events as store
from app.db.events import Event, EventText
from app.db.models import Circle, Job, MediaObject, Membership
from app.db.models import User as DbUser
from app.media_storage import get_media_storage
from app.tokens import issue_token

DAY = date(2030, 1, 14)
NOW = datetime(2030, 1, 10, 9, 0, tzinfo=IST)
DUE = datetime(2030, 1, 13, 18, 0, tzinfo=IST)
SENTENCE = "Tomorrow is Sankranti. Please join the prayer at six in the evening."


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    moment = {"now": NOW}
    monkeypatch.setattr(events, "_now", lambda: moment["now"])
    return moment


def _person(db, *, role="elder", language="te", **fields) -> DbUser:
    user = DbUser(name="P", preferred_language=language, role=role, **fields)
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def admin(db_session):
    return _person(db_session, role="admin", language="en")


@pytest.fixture
def elder(db_session):
    return _person(db_session)


def _as(user) -> dict:
    return {"Authorization": f"Bearer {issue_token(str(user.id))}"}


def _body(**over) -> dict:
    return {
        "date": DAY.isoformat(),
        "start_time": "18:00:00",
        "titles": {"en": "Sankranti", "te": "సంక్రాంతి"},
        "place": "Main hall",
        "reminder_text": SENTENCE,
        **over,
    }


def _made(client, admin, **over) -> dict:
    response = client.post("/events", json=_body(**over), headers=_as(admin))
    assert response.status_code == 201, response.text
    return response.json()


def _render_jobs(db, event_id) -> list[Job]:
    rows = db.scalars(select(Job).where(Job.job_type == "event_render").order_by(Job.created_at))
    return [job for job in rows if job.payload["event_id"] == event_id]


def _media(db, author, data: bytes) -> MediaObject:
    sha = hashlib.sha256(data).hexdigest()
    found = db.scalar(
        select(MediaObject).where(MediaObject.author_id == author.id, MediaObject.sha256_hex == sha)
    )
    if found is not None:
        return found
    media = MediaObject(
        id=uuid.uuid4(),
        author_id=author.id,
        format="wav_pcm16",
        sha256_hex=sha,
        size_bytes=len(data),
    )
    get_media_storage().put(str(media.id), data)
    db.add(media)
    db.flush()
    return media


def _rendered(db, admin, event_id, languages=("te", "hi"), *, data=None) -> None:
    """What the `event_render` job leaves behind: words, voices, and no job still queued."""
    rows = store.texts(db, uuid.UUID(event_id))
    for language in languages:
        sound = data or f"{event_id}-{language}".encode()
        rows[language].text = f"[{language}] {SENTENCE}"
        rows[language].audio_media_object_id = _media(db, admin, sound).id
    for job in _render_jobs(db, event_id):
        job.status = "done"
    db.commit()


def _publish(client, admin, event_id, **body):
    return client.post(f"/events/{event_id}/publish", json=body, headers=_as(admin))


def _published(client, db, admin, **over) -> dict:
    made = _made(client, admin, **over)
    _rendered(db, admin, made["id"])
    response = _publish(client, admin, made["id"])
    assert response.status_code == 200, response.text
    return response.json()


def _patch(client, admin, event_id, **body):
    return client.patch(f"/events/{event_id}", json=body, headers=_as(admin))


def _manage(client, admin) -> list[dict]:
    response = client.get("/events/manage", params={"from": DAY, "to": DAY}, headers=_as(admin))
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _list(client, user, start=DAY, end=DAY):
    return client.get("/events", params={"from": start, "to": end}, headers=_as(user))


def _read(client, user, event_id):
    return client.get(f"/events/{event_id}", headers=_as(user))


def _audio(client, user, event_id):
    return client.get(f"/events/{event_id}/audio", headers=_as(user))


# --- who may write -------------------------------------------------------------------------------

_ADMIN_ROUTES = [
    ("post", "/events", {"json": _body()}),
    ("get", "/events/manage", {"params": {"from": DAY, "to": DAY}}),
    ("patch", "/events/{id}", {"json": {"place": "x"}}),
    ("post", "/events/{id}/publish", {"json": {}}),
    ("post", "/events/{id}/cancel", {}),
    ("delete", "/events/{id}", {}),
    ("get", "/events/{id}/renderings/te/audio", {}),
]


@pytest.mark.parametrize("method,path,extra", _ADMIN_ROUTES)
def test_only_a_signed_admin_may_write_or_see_drafts(
    client, db_session, admin, elder, method, path, extra
):
    url = path.format(id=_made(client, admin)["id"])
    legacy = {"Authorization": f"Bearer {admin.id}"}

    assert client.request(method, url, **extra).status_code == 401
    assert client.request(method, url, headers=legacy, **extra).status_code == 401
    assert client.request(method, url, headers=_as(elder), **extra).status_code == 403
    assert len(db_session.scalars(select(Event)).all()) == 1
    assert db_session.scalars(select(Event)).one().status == "draft"


# --- making and changing -------------------------------------------------------------------------


def test_a_new_event_is_a_draft_with_one_render_job(client, db_session, admin):
    made = _made(client, admin)

    assert made["status"] == "draft" and made["reminder_state"] == "not_scheduled"
    assert datetime.fromisoformat(made["reminder_due_at"]) == DUE, "6 pm the day before"
    assert made["created_by"] == str(admin.id)
    assert [row["language"] for row in made["languages"]] == ["en", "te", "hi"]
    (job,) = _render_jobs(db_session, made["id"])
    assert job.payload == {"event_id": made["id"], "text_version": 1}


def test_manage_is_not_read_as_an_event_id(client, db_session, admin):
    made = _made(client, admin)
    assert [item["id"] for item in _manage(client, admin)] == [made["id"]]


def test_a_new_sentence_empties_the_renderings_and_renders_again(client, db_session, admin):
    made = _made(client, admin)
    _rendered(db_session, admin, made["id"])
    old = [
        r.audio_media_object_id
        for r in db_session.scalars(select(EventText))
        if r.audio_media_object_id
    ]

    changed = _patch(client, admin, made["id"], reminder_text="Come at five.")

    assert changed.status_code == 200, changed.text
    te = changed.json()["languages"][1]
    assert (te["text"], te["has_audio"]) == (None, False)
    assert [j.payload["text_version"] for j in _render_jobs(db_session, made["id"])] == [1, 2]
    db_session.expire_all()
    assert db_session.scalars(select(MediaObject).where(MediaObject.id.in_(old))).all() == []
    assert all(get_media_storage().get(str(media_id)) is None for media_id in old)


@pytest.mark.parametrize(
    "change", [{"place": "Hall two"}, {"start_time": "17:00:00"}, {"titles": {"hi": "संक्रांति"}}]
)
def test_changing_a_place_time_or_title_does_not_render_again(client, db_session, admin, change):
    made = _published(client, db_session, admin)

    changed = _patch(client, admin, made["id"], **change)

    assert changed.status_code == 200
    assert changed.json()["status"] == "draft", "a published event goes back to draft"
    assert changed.json()["languages"][1]["has_audio"] is True
    assert len(_render_jobs(db_session, made["id"])) == 1


def test_a_patch_that_changes_nothing_leaves_it_published(client, db_session, admin):
    made = _published(client, db_session, admin)
    assert _patch(client, admin, made["id"], place="Main hall").json()["status"] == "published"


def test_once_the_reminder_has_gone_out_a_patch_is_refused(client, db_session, admin):
    made = _published(client, db_session, admin)
    db_session.get(Event, uuid.UUID(made["id"])).reminded_at = DUE
    db_session.commit()

    assert _patch(client, admin, made["id"], place="x").status_code == 409
    assert _manage(client, admin)[0]["reminder_state"] == "sent"
    assert _manage(client, admin)[0]["reminder_will_be_sent"] is False


def test_a_reminder_after_the_event_is_refused(client, db_session, admin):
    after = datetime(2030, 1, 15, 0, 0, tzinfo=IST).isoformat()
    refused = client.post("/events", json=_body(reminder_due_at=after), headers=_as(admin))
    assert refused.status_code == 422
    assert db_session.scalars(select(Event)).all() == []

    made = _made(client, admin)
    assert _patch(client, admin, made["id"], reminder_due_at=after).status_code == 422
    assert datetime.fromisoformat(_manage(client, admin)[0]["reminder_due_at"]) == DUE


# A reminder time already past is accepted; the answer says whether it will still be sent: until the
# midnight that ends its own day, and never after the event.
@pytest.mark.parametrize(
    "now,sent",
    [
        (datetime(2030, 1, 13, 23, 59, tzinfo=IST), True),
        (datetime(2030, 1, 14, 0, 0, tzinfo=IST), False),
    ],
)
def test_a_reminder_time_already_past_says_whether_it_will_still_be_sent(
    client, db_session, admin, clock, now, sent
):
    clock["now"] = now
    made = _made(client, admin)
    assert made["reminder_will_be_sent"] is sent
    _rendered(db_session, admin, made["id"])

    published = _publish(client, admin, made["id"]).json()

    assert published["reminder_will_be_sent"] is sent
    assert published["reminder_state"] == ("scheduled" if sent else "missed")


def test_an_unknown_event_or_circle_is_a_404(client, db_session, admin):
    unknown = str(uuid.uuid4())
    for event_id in (unknown, "not-an-id"):
        assert _patch(client, admin, event_id, place="x").status_code == 404
        assert _publish(client, admin, event_id).status_code == 404
        assert client.delete(f"/events/{event_id}", headers=_as(admin)).status_code == 404
    for circle_id in (unknown, "not-an-id"):
        response = client.post("/events", json=_body(circle_id=circle_id), headers=_as(admin))
        assert response.status_code == 404
    assert db_session.scalars(select(Event)).all() == []


# --- publishing, cancelling, deleting ------------------------------------------------------------


@pytest.mark.parametrize("job_status", ["queued", "running"])
def test_publish_waits_while_a_render_is_still_running(client, db_session, admin, job_status):
    made = _made(client, admin)
    _render_jobs(db_session, made["id"])[0].status = job_status
    db_session.commit()

    for body in ({}, {"accept_missing_audio": True}):
        refused = _publish(client, admin, made["id"], **body)
        assert refused.status_code == 409 and "still being made" in refused.json()["detail"]
    assert _manage(client, admin)[0]["status"] == "draft"


def _reasons(client, admin) -> dict:
    """Why each spoken language is incomplete, as the admin's list reports it."""
    rows = _manage(client, admin)[0]["languages"]
    return {row["language"]: row["degraded_reason"] for row in rows if row["language"] != "en"}


@pytest.mark.parametrize(
    ("job_status", "reason"),
    [("queued", None), ("running", None), ("dead", "tts_skipped"), ("done", "tts_skipped")],
)
def test_a_voice_nobody_is_making_any_more_is_reported_missing(
    client, db_session, admin, job_status, reason
):
    """With the speech service down the job runs out of attempts. Without a reason the admin page
    would say "still being made" for ever."""
    made = _made(client, admin)
    _render_jobs(db_session, made["id"])[0].status = job_status
    db_session.commit()

    assert _reasons(client, admin) == {"te": reason, "hi": reason}


def test_only_the_voice_that_is_missing_gets_a_reason(client, db_session, admin):
    made = _made(client, admin)
    _rendered(db_session, admin, made["id"], languages=("te",))

    assert _reasons(client, admin) == {"te": None, "hi": "tts_skipped"}


def test_publish_names_the_languages_with_no_audio_unless_accepted(client, db_session, admin):
    made = _made(client, admin)
    _rendered(db_session, admin, made["id"], languages=("te",))

    refused = _publish(client, admin, made["id"])
    assert refused.status_code == 409
    assert refused.json()["detail"] == "No audio yet for: hi"

    accepted = _publish(client, admin, made["id"], accept_missing_audio=True)
    assert accepted.status_code == 200 and accepted.json()["status"] == "published"


def test_publishing_twice_changes_nothing(client, db_session, admin, clock):
    made = _published(client, db_session, admin)
    clock["now"] = NOW + timedelta(hours=1)

    again = _publish(client, admin, made["id"])

    assert again.status_code == 200
    assert again.json()["published_at"] == made["published_at"]


def test_cancel_works_on_a_published_event(client, db_session, admin):
    made = _published(client, db_session, admin)

    cancelled = client.post(f"/events/{made['id']}/cancel", headers=_as(admin))

    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["reminder_will_be_sent"] is False
    assert _publish(client, admin, made["id"]).status_code == 409
    assert client.delete(f"/events/{made['id']}", headers=_as(admin)).status_code == 409
    never = _made(client, admin)
    assert client.post(f"/events/{never['id']}/cancel", headers=_as(admin)).status_code == 409


def test_deleting_a_draft_removes_its_audio(client, db_session, admin):
    made = _made(client, admin)
    _rendered(db_session, admin, made["id"])
    audio = [
        r.audio_media_object_id
        for r in db_session.scalars(select(EventText))
        if r.audio_media_object_id
    ]

    response = client.delete(f"/events/{made['id']}", headers=_as(admin))

    assert response.status_code == 204 and len(audio) == 2
    db_session.expire_all()
    assert db_session.scalars(select(Event)).all() == []
    assert db_session.scalars(select(MediaObject).where(MediaObject.id.in_(audio))).all() == []
    assert all(get_media_storage().get(str(media_id)) is None for media_id in audio)


def test_deleting_a_draft_keeps_audio_another_event_also_uses(client, db_session, admin):
    """The same sentence by the same admin is stored once (media's sha256 rule)."""
    first, second = _made(client, admin), _made(client, admin)
    for made in (first, second):
        _rendered(db_session, admin, made["id"], languages=("te",), data=b"the same words")

    assert client.delete(f"/events/{first['id']}", headers=_as(admin)).status_code == 204

    preview = client.get(f"/events/{second['id']}/renderings/te/audio", headers=_as(admin))
    assert preview.status_code == 200 and preview.content == b"the same words"


def test_the_admin_hears_each_language_before_publishing(client, db_session, admin):
    made = _made(client, admin)
    _rendered(db_session, admin, made["id"], languages=("te",))
    url = f"/events/{made['id']}/renderings/"

    heard = client.get(url + "te/audio", headers=_as(admin))

    assert heard.status_code == 200 and heard.headers["content-type"] == "audio/wav"
    assert heard.content == f"{made['id']}-te".encode()
    for language in ("hi", "en", "kn"):
        assert client.get(url + f"{language}/audio", headers=_as(admin)).status_code == 404


# --- what an elder sees --------------------------------------------------------------------------


def test_a_draft_is_indistinguishable_from_an_unknown_id(client, db_session, admin, elder):
    made = _made(client, admin)

    draft = _read(client, elder, made["id"])
    unknown = _read(client, elder, str(uuid.uuid4()))

    assert (draft.status_code, draft.json()) == (404, unknown.json())
    assert _audio(client, elder, made["id"]).status_code == 404
    assert _list(client, elder).json()["items"] == []
    assert _read(client, admin, made["id"]).status_code == 404, "not even for the admin here"


def test_a_circles_event_is_only_for_its_members(client, db_session, admin, elder, clock):
    circle = Circle(name="Temple", created_by=admin.id)
    db_session.add(circle)
    db_session.flush()
    db_session.add(Membership(circle_id=circle.id, user_id=elder.id, role="member"))
    db_session.commit()
    outsider = _person(db_session)
    made = _published(client, db_session, admin, circle_id=str(circle.id))
    clock["now"] = DUE

    assert _read(client, elder, made["id"]).status_code == 200
    assert _audio(client, elder, made["id"]).status_code == 200
    assert _read(client, outsider, made["id"]).status_code == 404
    assert _audio(client, outsider, made["id"]).status_code == 404
    assert _list(client, outsider).json()["items"] == []


def test_the_title_and_words_are_the_readers_language_or_english_saying_which(
    client, db_session, admin, clock
):
    made = _made(client, admin)
    _rendered(db_session, admin, made["id"], languages=("te",))
    assert _publish(client, admin, made["id"], accept_missing_audio=True).status_code == 200
    clock["now"] = DUE
    cases = {
        "te": ("సంక్రాంతి", "te", True),
        "te-IN": ("సంక్రాంతి", "te", True),
        "hi": ("Sankranti", "en", False),  # no Hindi title typed, no Hindi words made
        "en": ("Sankranti", "en", False),
        "kn": ("Sankranti", "en", False),
    }
    for preferred, (title, language, translated) in cases.items():
        seen = _read(client, _person(db_session, language=preferred), made["id"]).json()
        assert seen["title"] == title, preferred
        reminder = seen["reminder"]
        assert (reminder["language"], reminder["translated"]) == (language, translated), preferred
        assert reminder["has_audio"] is (language == "te")


@pytest.mark.parametrize(
    "now,shown",
    [
        (DUE - timedelta(minutes=1), False),
        (DUE, True),
        (datetime(2030, 1, 14, 23, 59, tzinfo=IST), True),
        (datetime(2030, 1, 15, 0, 0, tzinfo=IST), False),
    ],
)
def test_the_reminder_and_its_sound_are_there_from_when_it_is_due_to_the_end_of_the_day(
    client, db_session, admin, elder, clock, now, shown
):
    made = _published(client, db_session, admin)
    clock["now"] = now

    assert (_read(client, elder, made["id"]).json()["reminder"] is not None) is shown
    heard = _audio(client, elder, made["id"])
    assert heard.status_code == (200 if shown else 404)
    if shown:
        assert heard.content == f"{made['id']}-te".encode()


def test_someone_who_turned_speech_off_gets_the_words_and_no_sound(
    client, db_session, admin, clock
):
    quiet = _person(db_session, tts_on=False)
    made = _published(client, db_session, admin)
    clock["now"] = DUE

    reminder = _read(client, quiet, made["id"]).json()["reminder"]

    assert reminder["text"] == f"[te] {SENTENCE}" and reminder["has_audio"] is False
    assert _audio(client, quiet, made["id"]).status_code == 404


def test_the_events_audio_cannot_be_fetched_as_a_media_file(
    client, db_session, admin, elder, clock
):
    made = _published(client, db_session, admin)
    clock["now"] = DUE
    media_id = store.texts(db_session, uuid.UUID(made["id"]))["te"].audio_media_object_id

    assert client.get(f"/media/{media_id}", headers=_as(elder)).status_code == 404


def test_a_cancelled_event_stays_listed_with_no_reminder(client, db_session, admin, elder, clock):
    made = _published(client, db_session, admin)
    client.post(f"/events/{made['id']}/cancel", headers=_as(admin))
    clock["now"] = DUE

    (seen,) = _list(client, elder).json()["items"]

    assert (seen["status"], seen["reminder"]) == ("cancelled", None)
    assert _audio(client, elder, made["id"]).status_code == 404


def test_elder_routes_need_a_sign_in(client, db_session, admin):
    made = _published(client, db_session, admin)
    assert client.get("/events", params={"from": DAY, "to": DAY}).status_code == 401
    assert client.get(f"/events/{made['id']}").status_code == 401
    assert client.get(f"/events/{made['id']}/audio").status_code == 401


@pytest.mark.parametrize(
    "start,end,status",
    [
        (DAY, DAY + timedelta(days=61), 200),
        (DAY, DAY + timedelta(days=62), 422),
        (DAY, DAY - timedelta(days=1), 422),
    ],
)
def test_the_range_is_one_to_62_days(client, db_session, elder, start, end, status):
    assert _list(client, elder, start, end).status_code == status


def test_the_list_is_one_query_for_events_and_one_for_their_texts(
    client, db_session, admin, elder, engine
):
    for start in ("09:00:00", "10:00:00", "11:00:00"):
        _published(client, db_session, admin, start_time=start)
    statements: list[str] = []

    def record(conn, cursor, statement, *args):
        statements.append(" ".join(statement.split()).lower())

    sa_event.listen(engine, "before_cursor_execute", record)
    try:
        response = _list(client, elder)
    finally:
        sa_event.remove(engine, "before_cursor_execute", record)

    assert [item["start_time"] for item in response.json()["items"]] == [
        "09:00:00",
        "10:00:00",
        "11:00:00",
    ]
    assert sum("from events " in s for s in statements) == 1
    assert sum("from event_texts " in s for s in statements) == 1
    assert not any("from media_objects" in s for s in statements)


def test_a_time_is_compared_as_an_instant_whatever_zone_it_is_written_in(client, db_session, admin):
    """18:00 in India is 12:30 UTC; either way of writing it is the same reminder."""
    made = _made(client, admin, reminder_due_at=DUE.astimezone(UTC).isoformat())
    assert datetime.fromisoformat(made["reminder_due_at"]) == DUE

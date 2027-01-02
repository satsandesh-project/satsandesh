"""`/pranams/*`: the real gateway against contracts/chat/pranams.py. Real Postgres, real signed
tokens, real uploads through `POST /media`. No AI service is called: the jobs are tested in
tests/test_pranams_job.py and here they are only queued."""

import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from contracts.chat.pranams import (
    MyPranam,
    PranamAnnouncementList,
    PranamReviewItem,
    PranamReviewList,
    PranamWall,
)

from app import pranams_job
from app.db import pranams as store
from app.db.models import Job, MediaObject, Membership
from app.erasure import REMOVED_TEXT, erase_user
from app.tokens import issue_token
from tests._pranams import announcement, circle, person


def _as(user):
    return {"Authorization": f"Bearer {issue_token(user.id)}"}


def _upload(client, who, data=None) -> str:
    response = client.post(
        "/media",
        params={"format": "wav_pcm16", "duration_ms": 4000},
        content=data or uuid.uuid4().bytes,
        headers=_as(who),
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["uri"]


def _body(uri, duration_ms=4000, request_id=None, **extra):
    return {
        "media_ref": {"uri": uri, "format": "wav_pcm16", "duration_ms": duration_ms},
        "client_request_id": str(request_id or uuid.uuid4()),
        **extra,
    }


def _send(client, who, message, **body):
    body = body or _body(_upload(client, who))
    return client.post(f"/pranams/announcements/{message.id}", json=body, headers=_as(who))


def _sent(client, who, message) -> MyPranam:
    response = _send(client, who, message)
    assert response.status_code == 201, response.text
    return MyPranam.model_validate(response.json())


class World:
    """An elder and a moderator, one announcement in the elder's circle, and a stranger."""

    def __init__(self, db, client):
        self.db, self.client = db, client
        self.elder = person(db, "Lakshmi")
        self.friend = person(db, "Ravi", language="en")
        self.stranger = person(db, "Kiran")
        self.mod = person(db, "Office", "moderator")
        self.circle = circle(db, self.elder, self.friend)
        [self.message] = announcement(db, self.circle, author=self.mod)

    def checked(self, who=None) -> str:
        """A pranam that has been sent and checked, waiting for a person."""
        who = who or self.elder
        pranam_id = _sent(self.client, who, self.message).id
        assert store.finish_checking(self.db, uuid.UUID(pranam_id))
        self.db.commit()
        return pranam_id

    def act(self, pranam_id, what, who=None, **body):
        body = body or ({"show_words": False} if what == "approve" else {"reason": "unclear"})
        return self.client.post(
            f"/pranams/{pranam_id}/{what}", json=body, headers=_as(who or self.mod)
        )

    def shown(self, who=None) -> str:
        pranam_id = self.checked(who)
        assert self.act(pranam_id, "approve").status_code == 200
        return pranam_id

    def get(self, path, who=None):
        return self.client.get(f"/pranams{path}", headers=_as(who or self.elder))

    def wall(self, who=None) -> PranamWall:
        response = self.get(f"/announcements/{self.message.id}", who)
        assert response.status_code == 200, response.text
        return PranamWall.model_validate(response.json())


@pytest.fixture()
def w(db_session, client):
    return World(db_session, client)


# --- which announcements there are --------------------------------------------------------------


def test_the_list_is_my_circles_announcements_newest_first(w):
    [later] = announcement(w.db, w.circle, text="Bhajan on Friday", author=w.mod)
    announcement(w.db, circle(w.db, w.stranger), text="not mine")
    listed = PranamAnnouncementList.model_validate(w.get("/announcements").json())
    assert [c.message_id for c in listed.items] == [str(later.id), str(w.message.id)]
    assert [c.text for c in listed.items] == ["Bhajan on Friday", "Satsang on Sunday"]
    assert listed.items[0].my_pranam is None and not listed.has_more
    older = w.get(f"/announcements?before={later.id}").json()["items"]
    assert [c["message_id"] for c in older] == [str(w.message.id)]


def test_one_announcement_sent_to_two_of_my_circles_is_one_card(w):
    other = circle(w.db, w.elder)
    one, two = announcement(w.db, w.circle, other, text="To all", author=w.mod)
    items = w.get("/announcements").json()["items"]
    assert [c["text"] for c in items] == ["To all", "Satsang on Sunday"]
    assert items[0]["message_id"] in (str(one.id), str(two.id))


def _not_an_announcement(w, why):
    db = w.db
    if why == "a group circle":
        return announcement(db, circle(db, w.elder, kind="group"), author=w.mod)[0].id
    if why == "not yet sent":
        return announcement(db, w.circle, text="later", status="pending", author=w.mod)[0].id
    if why == "held":
        return announcement(db, w.circle, text="held", status="held", author=w.mod)[0].id
    if why == "another circle's":
        return announcement(db, circle(db, w.stranger), text="theirs")[0].id
    [message] = announcement(db, w.circle, text=why, author=w.mod)
    column = "deleted_at = now()" if why == "deleted" else "created_at = now() - interval '31 days'"
    db.execute(sa.text(f"UPDATE messages SET {column} WHERE id = :id"), {"id": message.id})
    db.commit()
    return message.id


@pytest.mark.parametrize(
    "why",
    ["a group circle", "not yet sent", "held", "another circle's", "deleted", "31 days old"],
)
def test_anything_else_is_the_same_404_as_an_unknown_id(w, why):
    message_id = _not_an_announcement(w, why)
    unknown = w.get(f"/announcements/{uuid.uuid4()}")
    assert unknown.status_code == 404
    for response in (
        w.get(f"/announcements/{message_id}"),
        w.client.post(
            f"/pranams/announcements/{message_id}",
            json=_body(_upload(w.client, w.elder)),
            headers=_as(w.elder),
        ),
    ):
        assert (response.status_code, response.json()) == (404, unknown.json())
    assert [c["text"] for c in w.get("/announcements").json()["items"]] == ["Satsang on Sunday"]


def test_a_stranger_gets_404_on_the_wall_and_to_respond(w):
    assert w.get(f"/announcements/{w.message.id}", w.stranger).status_code == 404
    assert _send(w.client, w.stranger, w.message).status_code == 404
    assert w.get("/announcements/not-an-id").status_code == 404


# --- sending one --------------------------------------------------------------------------------


def test_an_elder_who_may_not_post_to_the_circle_may_still_respond(w):
    refused = w.client.post(
        "/messages",
        json={
            "client_msg_id": str(uuid.uuid4()),
            "target_type": "circle",
            "target_id": str(w.circle.id),
            "kind": "text",
            "text": "hello",
        },
        headers=_as(w.elder),
    )
    assert refused.status_code == 403, "an elder cannot post in an announcement circle"
    mine = _sent(w.client, w.elder, w.message)
    assert mine.state == "being_checked" and mine.notice_text is None


def test_the_row_and_its_job_are_saved_together(w):
    mine = _sent(w.client, w.elder, w.message)
    [job] = w.db.scalars(sa.select(Job).where(Job.job_type == pranams_job.JOB_TYPE))
    assert job.payload == {"pranam_id": mine.id}
    row = store.get_pranam(w.db, uuid.UUID(mine.id))
    assert (row.status, row.duration_ms, row.source_language) == ("received", 4000, "te")


def test_a_retry_is_the_same_pranam_and_queues_nothing_more(w):
    body = _body(_upload(w.client, w.elder), source_lang="hi")
    first, again = (_send(w.client, w.elder, w.message, **body) for _ in range(2))
    assert first.status_code == again.status_code == 201
    assert first.json() == again.json()
    assert w.db.scalar(sa.select(sa.func.count()).select_from(Job)) == 1
    [other] = announcement(w.db, w.circle, text="another", author=w.mod)
    assert _send(w.client, w.elder, other, **body).status_code == 409


def test_a_second_live_one_is_refused(w):
    first = _sent(w.client, w.elder, w.message)
    assert _send(w.client, w.elder, w.message).status_code == 409
    w.client.post(f"/pranams/{first.id}/withdraw", headers=_as(w.elder))
    assert _send(w.client, w.elder, w.message).status_code == 201


def test_ten_a_day_whatever_became_of_them(w):
    for _ in range(10):
        mine = _sent(w.client, w.elder, w.message)
        w.client.post(f"/pranams/{mine.id}/withdraw", headers=_as(w.elder))
    assert _send(w.client, w.elder, w.message).status_code == 429
    w.db.execute(sa.text("UPDATE pranams SET created_at = now() - interval '25 hours'"))
    w.db.commit()
    assert _send(w.client, w.elder, w.message).status_code == 201


@pytest.mark.parametrize(
    "why", ["someone else's", "unknown", "over 256 KiB", "too short", "too long", "no length", "ta"]
)
def test_what_cannot_be_sent(w, why):
    uri = _upload(w.client, w.elder)
    body = _body(uri)
    if why == "someone else's":
        body = _body(_upload(w.client, w.friend))
    if why == "unknown":
        body = _body(f"media:{uuid.uuid4()}")
    if why == "over 256 KiB":
        body = _body(_upload(w.client, w.elder, b"\0" * (256 * 1024 + 1)))
    if why in ("too short", "too long"):
        body = _body(uri, duration_ms=999 if why == "too short" else 15_001)
    if why == "no length":
        del body["media_ref"]["duration_ms"]
    if why == "ta":
        body = _body(uri, source_lang="ta")
    assert _send(w.client, w.elder, w.message, **body).status_code == 422
    assert w.db.scalar(sa.select(sa.func.count()).select_from(Job)) == 0


def test_exactly_256_kib_and_15_seconds_is_accepted(w):
    uri = _upload(w.client, w.elder, b"\0" * (256 * 1024))
    assert _send(w.client, w.elder, w.message, **_body(uri, 15_000)).status_code == 201


# --- the wall and the audio ---------------------------------------------------------------------


def test_the_wall_shows_approved_voices_and_marks_mine(w):
    w.shown(w.friend)
    w.checked(w.elder)  # waiting: on nobody's wall

    mine, theirs = w.wall(w.elder), w.wall(w.friend)

    assert [(t.display_name, t.seconds, t.is_mine) for t in mine.items] == [("Ravi", 4, False)]
    assert [t.is_mine for t in theirs.items] == [True]
    assert mine.announcement.my_pranam.state == "being_checked", "my own, in whatever state"
    assert theirs.announcement.my_pranam.state == "on_the_wall"
    assert mine.items[0].words is None


def test_a_legacy_name_is_a_devotee_and_no_id_is_on_a_tile(w):
    w.friend.name = "Test Elder"
    w.db.commit()
    w.shown(w.friend)
    [tile] = w.get(f"/announcements/{w.message.id}").json()["items"]
    assert tile["display_name"] == "A devotee"
    assert str(w.friend.id) not in str(tile)


def test_the_words_are_in_the_readers_language_or_else_the_authors(w):
    pranam_id = uuid.UUID(w.checked(w.elder))
    w.db.execute(
        sa.text(
            "UPDATE pranams SET transcript = 'నమస్కారం', source_language = 'te', "
            "pivot_text_en = 'Salutations' WHERE id = :id"
        ),
        {"id": pranam_id},
    )
    w.db.commit()
    assert w.act(pranam_id, "approve", show_words=True).status_code == 200
    [job] = w.db.scalars(sa.select(Job).where(Job.job_type == pranams_job.WORDS_JOB_TYPE))
    assert job.payload == {"pranam_id": str(pranam_id)}

    [tile] = w.wall(w.friend).items  # reads English; the job has not run
    assert (tile.words.text, tile.words.language, tile.words.translated) == ("నమస్కారం", "te", False)

    store.save_word(w.db, pranam_id, "en", "Salutations")
    w.db.commit()
    [tile] = w.wall(w.friend).items
    assert (tile.words.text, tile.words.language, tile.words.translated) == (
        "Salutations",
        "en",
        True,
    )


def test_voice_only_shows_no_words_and_queues_no_render(w):
    w.shown()
    assert w.wall().items[0].words is None
    assert not list(w.db.scalars(sa.select(Job).where(Job.job_type == pranams_job.WORDS_JOB_TYPE)))


def test_who_may_hear_it(w):
    pranam_id = w.checked(w.elder)
    path = f"/{pranam_id}/audio"
    others = (w.friend, w.stranger, w.mod)

    assert w.get(path).status_code == 200
    assert [w.get(path, o).status_code for o in others] == [404, 404, 404]
    w.act(pranam_id, "approve")
    heard = w.get(path, w.friend)
    assert heard.status_code == 200 and heard.headers["content-type"].startswith("audio/")
    assert [w.get(path, o).status_code for o in (w.stranger, w.mod)] == [404, 404]
    w.act(pranam_id, "remove")
    assert w.get(path, w.friend).status_code == 404
    assert w.get(path).status_code == 200, "my own, still"


def test_media_is_not_opened_wider(w):
    pranam_id = w.shown(w.elder)
    media_id = store.get_pranam(w.db, uuid.UUID(pranam_id)).media_object_id
    assert w.client.get(f"/media/{media_id}", headers=_as(w.friend)).status_code == 404


@pytest.mark.parametrize("state", ["received", "waiting", "shown", "declined", "removed"])
def test_withdraw_takes_effect_at_once_whatever_the_state(w, state):
    if state == "received":
        pranam_id = _sent(w.client, w.elder, w.message).id
    elif state == "waiting":
        pranam_id = w.checked()
    else:
        pranam_id = w.checked()
        if state == "declined":
            w.act(pranam_id, "decline")
        else:
            w.act(pranam_id, "approve")
        if state == "removed":
            w.act(pranam_id, "remove")

    for _ in range(2):
        response = w.client.post(f"/pranams/{pranam_id}/withdraw", headers=_as(w.elder))
        assert response.status_code == 200, response.text
        assert response.json()["state"] == "taken_back" and response.json()["notice_text"] is None

    assert w.wall(w.friend).items == []
    assert w.get(f"/{pranam_id}/audio", w.friend).status_code == 404
    assert w.get(f"/review/{pranam_id}/audio", w.mod).status_code == 404
    assert w.act(pranam_id, "approve").status_code == 409


def test_only_the_author_can_take_it_back(w):
    pranam_id = w.shown(w.elder)
    for other in (w.friend, w.mod):
        response = w.client.post(f"/pranams/{pranam_id}/withdraw", headers=_as(other))
        assert response.status_code == 404
    assert len(w.wall().items) == 1


@pytest.mark.parametrize("what", ["decline", "remove"])
def test_the_author_is_told_gently_in_their_language_and_never_why(w, what):
    pranam_id = w.checked(w.elder)
    store.add_advice(
        w.db,
        uuid.UUID(pranam_id),
        label="E_HARMFUL",
        action="BLOCK",
        confidence=0.9,
        rationale="a private rationale",
        policy_version="p",
        model_version="m",
    )
    w.db.commit()
    if what == "remove":
        w.act(pranam_id, "approve")
    w.act(pranam_id, what, reason="hurtful")

    card = w.get("/announcements").json()["items"][0]
    mine = card["my_pranam"]
    assert mine["state"] == "not_put_on_the_wall"
    assert mine["notice_language"] == "te" and "ప్రణామం" in mine["notice_text"]
    everything = str(card) + str(w.get(f"/announcements/{w.message.id}").json())
    for private in ("E_HARMFUL", "BLOCK", "hurtful", "private rationale"):
        assert private not in everything


# --- the moderator ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/pranams/review"),
        ("get", "/pranams/review/{id}/audio"),
        ("post", "/pranams/{id}/approve"),
        ("post", "/pranams/{id}/decline"),
        ("post", "/pranams/{id}/remove"),
    ],
)
def test_review_needs_a_signed_token_and_a_moderator(w, method, path):
    url = path.format(id=w.checked())
    body = {"json": {"show_words": False, "reason": "other"}} if method == "post" else {}

    def status(headers):
        return getattr(w.client, method)(url, headers=headers, **body).status_code

    assert status({}) == 401
    assert status({"Authorization": f"Bearer {w.mod.id}"}) == 401, "a legacy token"
    assert status(_as(w.elder)) == 403
    [state] = w.db.execute(sa.text("SELECT status FROM pranams")).scalars()
    assert state == "waiting", "a refused call moved nothing"


def test_the_queue_is_oldest_first_and_says_what_the_computer_thought(w):
    first, second = w.checked(w.elder), w.checked(w.friend)
    listed = PranamReviewList.model_validate(w.get("/review", w.mod).json())
    assert [item.id for item in listed.items] == [first, second]
    item = listed.items[0]
    assert (item.display_name, item.seconds, item.advice, item.is_mine) == (
        "Lakshmi",
        4,
        None,
        False,
    )
    assert item.announcement.text == "Satsang on Sunday"
    assert w.get(f"/review/{first}/audio", w.mod).status_code == 200


def test_the_other_lists_are_newest_decision_first(w):
    first, second = w.checked(w.elder), w.checked(w.friend)
    w.act(second, "decline")
    w.act(first, "decline")
    items = w.get("/review?state=declined", w.mod).json()["items"]
    assert [item["id"] for item in items] == [first, second]


def test_the_first_moderator_wins_and_the_second_is_told_the_state(w):
    pranam_id = w.checked()
    other = person(w.db, "Admin", "admin")
    done = w.act(pranam_id, "approve")
    item = PranamReviewItem.model_validate(done.json())
    assert (item.state, item.shown_at is not None) == ("shown", True)
    for what in ("approve", "decline"):
        late = w.act(pranam_id, what, who=other)
        assert late.status_code == 409 and "shown" in late.json()["detail"]
    trail = store.events_of(w.db, uuid.UUID(pranam_id))
    assert [(e.what, e.actor_id) for e in trail] == [("approved", w.mod.id)]


def test_words_cannot_be_approved_when_there_are_none(w):
    pranam_id = w.checked()
    assert w.act(pranam_id, "approve", show_words=True).status_code == 409
    assert w.get("/review", w.mod).json()["items"][0]["state"] == "waiting"


def test_a_pranam_that_is_not_there_is_404(w):
    for what in ("approve", "decline", "remove"):
        assert w.act(uuid.uuid4(), what).status_code == 404
        assert w.act("not-an-id", what).status_code == 404


def test_a_job_that_died_is_noticed_when_a_list_is_read(w):
    for path, who in (("/review", w.mod), ("/announcements", w.elder), (None, w.elder)):
        [message] = announcement(w.db, w.circle, text=f"for {path}", author=w.mod)
        mine = _sent(w.client, w.elder, message)
        w.db.execute(sa.text("UPDATE jobs SET status = 'dead'"))
        w.db.commit()
        w.get(path or f"/announcements/{message.id}", who)
        w.db.expire_all()
        assert store.get_pranam(w.db, uuid.UUID(mine.id)).status == "waiting", path


# --- queries ------------------------------------------------------------------------------------


def _queries(engine, call) -> int:
    seen = []

    def count(conn, cursor, statement, *rest):
        seen.append(statement)

    sa.event.listen(engine, "before_cursor_execute", count)
    try:
        assert call().status_code == 200
    finally:
        sa.event.remove(engine, "before_cursor_execute", count)
    return len(seen)


def test_the_lists_cost_the_same_queries_however_long_they_are(w, engine):
    def measure():
        w.db.expire_all()
        return (
            _queries(engine, lambda: w.get("/announcements")),
            _queries(engine, lambda: w.get(f"/announcements/{w.message.id}", w.friend)),
            _queries(engine, lambda: w.get("/review", w.mod)),
            _queries(engine, lambda: w.get("/review?state=shown", w.mod)),
        )

    def add(number):
        who = person(w.db, f"member {number}")
        w.db.add(Membership(circle_id=w.circle.id, user_id=who.id))
        w.db.commit()
        w.shown(who)
        w.checked(person_in_circle(number))
        announcement(w.db, w.circle, text=f"announcement {number}", author=w.mod)

    def person_in_circle(number):
        who = person(w.db, f"waiting {number}")
        w.db.add(Membership(circle_id=w.circle.id, user_id=who.id))
        w.db.commit()
        return who

    add(0)
    few = measure()
    for number in range(1, 9):
        add(number)
    many = measure()

    assert len(w.wall(w.friend).items) == 9 and len(w.get("/announcements").json()["items"]) == 10
    print(f"\nqueries, 1 tile vs 9 (list, wall, review, shown): {few} {many}")
    assert few == many


def test_a_moderator_cannot_approve_their_own(w):
    w.db.add(Membership(circle_id=w.circle.id, user_id=w.mod.id))
    w.db.commit()
    pranam_id = w.checked(w.mod)
    for show_words in (False, True):
        refused = w.act(pranam_id, "approve", show_words=show_words)
        assert refused.status_code == 403, refused.text
    assert "approved" not in [e.what for e in store.events_of(w.db, uuid.UUID(pranam_id))]
    # another moderator can
    other = person(w.db, "Admin", "admin")
    assert w.act(pranam_id, "approve", who=other).status_code == 200


def test_one_whose_recording_is_gone_cannot_be_put_up(w):
    pranam_id = w.checked()
    row = store.get_pranam(w.db, uuid.UUID(pranam_id))
    w.db.delete(w.db.get(MediaObject, row.media_object_id))  # what the 30-day sweep does
    w.db.commit()
    refused = w.act(pranam_id, "approve")
    assert refused.status_code == 409 and "recording" in refused.json()["detail"]
    assert w.get("/review", w.mod).json()["items"][0]["state"] == "waiting"
    assert w.act(pranam_id, "decline").status_code == 200  # it can still be cleared away


def test_the_review_list_still_works_when_an_announcements_author_was_erased(w):
    pranam_id = w.checked()
    w.mod.role = "elder"  # a role has to be taken away before an erasure
    w.db.commit()
    other = person(w.db, "Second office", "moderator")
    erase_user(w.db, w.mod.id, by=other.id, now=datetime.now(UTC))
    w.db.commit()
    listed = PranamReviewList.model_validate(w.get("/review", other).json())
    assert [(i.id, i.announcement.text) for i in listed.items] == [(pranam_id, REMOVED_TEXT)]
    assert w.get("/announcements").json()["items"] == []  # the elders do not see it any more

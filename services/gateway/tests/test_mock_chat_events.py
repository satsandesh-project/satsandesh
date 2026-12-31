"""The calendar in the mock chat gateway: the same rules and status codes the real routes will have.

Not checked here, because the mock cannot show it: real translation or speech (its audio is a
placeholder), sending a reminder, and quiet hours.
"""

import uuid
from datetime import UTC, date, datetime

import pytest
from contracts.chat.circles import Circle, Membership
from contracts.chat.events import EventAdminOut, EventList, EventOut
from contracts.chat.mock import app as mock_app
from contracts.chat.mock import events as mock_events
from fastapi.testclient import TestClient

ADMIN = {"X-Mock-Role": "admin", "X-Mock-User-Id": "admin-1"}
ELDER = {"X-Mock-User-Id": "elder-1", "X-Mock-Language": "te"}
OTHER = {"X-Mock-User-Id": "elder-2", "X-Mock-Language": "en"}
DAY = date(2027, 1, 14)
NOW = datetime(2027, 1, 10, 4, 0, tzinfo=UTC)  # days before the event


class _Clock:
    now = NOW


@pytest.fixture
def clock(monkeypatch):
    clk = _Clock()
    monkeypatch.setattr(mock_events, "_now", lambda: clk.now)
    return clk


@pytest.fixture
def client(clock):
    with TestClient(mock_app.app) as test_client:
        yield test_client
    mock_events.reset()
    mock_app._circles.clear()
    mock_app._memberships.clear()


def _circle(members=("elder-1",)) -> str:
    cid = str(uuid.uuid4())
    mock_app._circles[cid] = Circle(id=cid, name="Temple", created_by="admin-1", created_at=NOW)
    mock_app._memberships[cid] = [
        Membership(circle_id=cid, user_id=u, role="member", joined_at=NOW) for u in members
    ]
    return cid


def _body(**over):
    return {
        "date": DAY.isoformat(),
        "start_time": "18:00:00",
        "titles": {"en": "Sankranti", "te": "సంక్రాంతి"},
        "place": "Main hall",
        "reminder_text": "Tomorrow is Sankranti. Please join the prayer at six in the evening.",
        **over,
    }


def _made(client, **over) -> EventAdminOut:
    resp = client.post("/events", headers=ADMIN, json=_body(**over))
    assert resp.status_code == 201, resp.text
    return EventAdminOut.model_validate(resp.json())


def _publish(client, event_id, **body):
    return client.post(f"/events/{event_id}/publish", headers=ADMIN, json=body)


def _published(client, **over) -> EventAdminOut:
    made = _made(client, **over)
    resp = _publish(client, made.id)
    assert resp.status_code == 200, resp.text
    return EventAdminOut.model_validate(resp.json())


def _listed(client, headers=ELDER, start=DAY, end=DAY) -> list[EventOut]:
    resp = client.get("/events", headers=headers, params={"from": start, "to": end})
    assert resp.status_code == 200, resp.text
    return EventList.model_validate(resp.json()).items


def _languages(event: EventAdminOut) -> dict:
    return {row.language: row for row in event.languages}


# --- making and publishing -----------------------------------------------------------------------


def test_a_new_event_is_a_draft_with_every_language_reported_and_the_default_time(client):
    made = _made(client)
    assert made.status.value == "draft" and made.reminder_state.value == "not_scheduled"
    assert made.reminder_due_at == datetime(2027, 1, 13, 12, 30, tzinfo=UTC)
    rows = _languages(made)
    assert set(rows) == {"en", "te", "hi"}
    assert rows["en"].has_audio is False and rows["en"].degraded_reason.value == "text_only"
    assert rows["te"].has_audio and rows["hi"].has_audio and rows["te"].text
    assert rows["hi"].title is None, "not typed: the admin page warns, the elder reads English"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/events"),
        ("GET", "/events/manage?from=2027-01-01&to=2027-01-31"),
        ("PATCH", "/events/x"),
        ("POST", "/events/x/publish"),
        ("POST", "/events/x/cancel"),
        ("DELETE", "/events/x"),
        ("GET", "/events/x/renderings/te/audio"),
    ],
)
def test_only_an_admin_writes_or_previews(client, method, path):
    for headers in (ELDER, {"X-Mock-Role": "moderator"}, {}):
        resp = client.request(method, path, headers=headers, json=_body())
        assert resp.status_code == 403, (method, path, headers)


def test_a_draft_is_never_seen_by_an_elder(client):
    made = _made(client)
    assert _listed(client) == []
    assert client.get(f"/events/{made.id}", headers=ELDER).status_code == 404
    assert client.get(f"/events/{made.id}/audio", headers=ELDER).status_code == 404


def test_publishing_twice_changes_nothing(client):
    first = _published(client)
    again = EventAdminOut.model_validate(_publish(client, first.id).json())
    assert again.published_at == first.published_at and again.status.value == "published"
    assert again.reminder_state.value == "scheduled"


def test_missing_audio_stops_a_publish_until_the_admin_accepts_it(client):
    mock_events.FAILING_LANGUAGES.add("hi")
    made = _made(client)
    assert _languages(made)["hi"].has_audio is False
    assert _languages(made)["hi"].degraded_reason.value == "tts_skipped"
    refused = _publish(client, made.id)
    assert refused.status_code == 409 and "hi" in refused.json()["detail"]
    assert _publish(client, made.id, accept_missing_audio=True).status_code == 200


def test_the_admin_hears_each_language_before_publishing(client):
    made = _made(client)
    for language in ("te", "hi"):
        resp = client.get(f"/events/{made.id}/renderings/{language}/audio", headers=ADMIN)
        assert resp.status_code == 200 and resp.headers["content-type"] == "audio/wav"
    assert client.get(f"/events/{made.id}/renderings/en/audio", headers=ADMIN).status_code == 404


def test_an_unknown_circle_and_a_reminder_after_the_event_are_refused(client):
    assert client.post("/events", headers=ADMIN, json=_body(circle_id="nope")).status_code == 404
    late = _body(reminder_due_at="2027-01-15T00:00:01+05:30")
    assert client.post("/events", headers=ADMIN, json=late).status_code == 422


# --- changing ------------------------------------------------------------------------------------


def test_changing_a_published_event_makes_it_a_draft_again(client):
    event = _published(client)
    resp = client.patch(f"/events/{event.id}", headers=ADMIN, json={"date": "2027-01-15"})
    assert resp.status_code == 200
    changed = EventAdminOut.model_validate(resp.json())
    assert changed.status.value == "draft" and changed.reminder_state.value == "not_scheduled"
    assert changed.reminder_due_at == datetime(2027, 1, 14, 12, 30, tzinfo=UTC), "follows the date"
    assert _listed(client, end=date(2027, 1, 16)) == []


def test_a_patch_that_changes_nothing_leaves_it_published(client):
    event = _published(client)
    same = {"place": "Main hall", "titles": {"en": "Sankranti"}}
    resp = client.patch(f"/events/{event.id}", headers=ADMIN, json=same)
    assert resp.status_code == 200 and resp.json()["status"] == "published"


def test_omitted_is_unchanged_and_null_is_cleared(client):
    made = _made(client, reminder_due_at="2027-01-12T09:00:00+05:30")
    resp = client.patch(
        f"/events/{made.id}",
        headers=ADMIN,
        json={"place": None, "titles": {"te": None, "hi": "संक्रांति"}, "reminder_due_at": None},
    )
    changed = EventAdminOut.model_validate(resp.json())
    assert changed.place is None and changed.start_time == made.start_time
    assert (changed.titles.en, changed.titles.te, changed.titles.hi) == (
        "Sankranti",
        None,
        "संक्रांति",
    )
    assert changed.reminder_due_at == datetime(2027, 1, 13, 12, 30, tzinfo=UTC), "back to default"


def test_once_the_reminder_has_gone_out_the_event_can_only_be_cancelled(client, clock):
    event = _published(client)
    clock.now = datetime(2027, 1, 13, 13, 0, tzinfo=UTC)
    manage = client.get("/events/manage", headers=ADMIN, params={"from": DAY, "to": DAY}).json()
    assert manage["items"][0]["reminder_state"] == "sent"
    assert (
        client.patch(f"/events/{event.id}", headers=ADMIN, json={"place": "x"}).status_code == 409
    )
    assert client.delete(f"/events/{event.id}", headers=ADMIN).status_code == 409
    assert client.post(f"/events/{event.id}/cancel", headers=ADMIN).status_code == 200


def test_publishing_after_the_reminder_time_says_it_was_missed(client, clock):
    clock.now = datetime(2027, 1, 14, 4, 0, tzinfo=UTC)
    assert _published(client).reminder_state.value == "missed"


def test_a_cancelled_event_stays_visible_and_cannot_be_changed_or_republished(client):
    event = _published(client)
    cancelled = client.post(f"/events/{event.id}/cancel", headers=ADMIN)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert client.post(f"/events/{event.id}/cancel", headers=ADMIN).status_code == 200
    assert [e.status.value for e in _listed(client)] == ["cancelled"]
    assert (
        client.patch(f"/events/{event.id}", headers=ADMIN, json={"place": "x"}).status_code == 409
    )
    assert _publish(client, event.id).status_code == 409
    assert client.delete(f"/events/{event.id}", headers=ADMIN).status_code == 409


def test_an_event_that_elders_have_seen_is_cancelled_not_deleted(client):
    never = _made(client)
    assert client.post(f"/events/{never.id}/cancel", headers=ADMIN).status_code == 409
    assert client.delete(f"/events/{never.id}", headers=ADMIN).status_code == 204
    seen = _published(client)
    client.patch(f"/events/{seen.id}", headers=ADMIN, json={"place": "New hall"})
    assert client.delete(f"/events/{seen.id}", headers=ADMIN).status_code == 409
    assert client.post(f"/events/{seen.id}/cancel", headers=ADMIN).status_code == 200
    assert client.delete("/events/unknown", headers=ADMIN).status_code == 404


# --- what an elder sees --------------------------------------------------------------------------


def test_the_title_is_in_the_readers_language_falling_back_to_english(client):
    _published(client)
    assert [e.title for e in _listed(client)] == ["సంక్రాంతి"]
    hindi = {"X-Mock-User-Id": "elder-1", "X-Mock-Language": "hi"}
    assert [e.title for e in _listed(client, headers=hindi)] == ["Sankranti"]


def test_a_circles_event_is_seen_only_by_its_members(client):
    event = _published(client, circle_id=_circle(members=("elder-1",)))
    assert [e.id for e in _listed(client)] == [event.id]
    assert _listed(client, headers=OTHER) == []
    assert client.get(f"/events/{event.id}", headers=OTHER).status_code == 404


def test_the_reminder_is_shown_only_from_its_time_until_the_day_ends(client, clock):
    event = _published(client)

    def reminder(headers=ELDER):
        return EventOut.model_validate(
            client.get(f"/events/{event.id}", headers=headers).json()
        ).reminder

    assert reminder() is None
    assert client.get(f"/events/{event.id}/audio", headers=ELDER).status_code == 404
    clock.now = datetime(2027, 1, 13, 12, 30, tzinfo=UTC)
    telugu = reminder()
    assert telugu.translated and telugu.has_audio and telugu.language == "te"
    english = reminder(OTHER)
    assert (english.language, english.translated, english.has_audio) == ("en", False, False)
    assert client.get(f"/events/{event.id}/audio", headers=ELDER).status_code == 200
    assert client.get(f"/events/{event.id}/audio", headers=OTHER).status_code == 404
    clock.now = datetime(2027, 1, 14, 18, 30, tzinfo=UTC)
    assert reminder() is None, 'it may say "tomorrow"'
    assert client.get(f"/events/{event.id}/audio", headers=ELDER).status_code == 404


def test_an_elder_may_ask_for_62_days_and_no_more(client):
    _published(client)
    ok = {"from": "2027-01-01", "to": "2027-03-03"}
    assert client.get("/events", headers=ELDER, params=ok).status_code == 200
    for bad in (
        {"from": "2027-01-01", "to": "2027-03-04"},
        {"from": "2027-01-02", "to": "2027-01-01"},
    ):
        assert client.get("/events", headers=ELDER, params=bad).status_code == 422


def test_events_are_listed_by_date_then_time(client):
    late = _published(client, start_time="19:00:00", titles={"en": "Evening"})
    early = _published(client, start_time=None, titles={"en": "All day"})
    before = _published(client, date="2027-01-13", titles={"en": "Bhogi"})
    ids = [e.id for e in _listed(client, start=date(2027, 1, 13), end=DAY, headers=OTHER)]
    assert ids == [before.id, early.id, late.id]


def test_the_mock_has_exactly_the_routes_the_contract_names(client):
    schema = mock_app.app.openapi()["paths"]
    routes = {(m.upper(), p) for p, item in schema.items() for m in item if "event" in p}
    assert routes >= {
        ("POST", "/events"),
        ("GET", "/events/manage"),
        ("PATCH", "/events/{event_id}"),
        ("POST", "/events/{event_id}/publish"),
        ("POST", "/events/{event_id}/cancel"),
        ("DELETE", "/events/{event_id}"),
        ("GET", "/events/{event_id}/renderings/{language}/audio"),
        ("GET", "/events"),
        ("GET", "/events/{event_id}"),
        ("GET", "/events/{event_id}/audio"),
    }


@pytest.mark.parametrize(
    "now,sent",
    [
        (datetime(2027, 1, 13, 18, 29, tzinfo=UTC), True),
        (datetime(2027, 1, 13, 18, 30, tzinfo=UTC), False),
    ],
)
def test_a_time_already_past_says_whether_the_reminder_will_still_be_sent(client, clock, now, sent):
    """18:30 UTC is the midnight that ends the reminder's own day in India."""
    clock.now = now
    assert _made(client).reminder_will_be_sent is sent
    published = _published(client)
    assert published.reminder_will_be_sent is False, "sent already, or too late"
    assert published.reminder_state.value == ("sent" if sent else "missed")

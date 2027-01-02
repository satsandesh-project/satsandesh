"""The Appeals page: what it lists, how the time left reads, and what each decision sends."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from admin_console import admin_console as queue
from admin_console.appeals import ui as appeals_ui
from admin_console.appeals.source import (
    FixtureAppealSource,
    GatewayAppealSource,
    build_appeal_source_from_env,
    set_source,
    time_left,
)
from admin_console.org import ui
from admin_console.source import FixtureQueueSource, GatewayQueueSource, ReviewConflict, SourceError
from fastapi.testclient import TestClient

import contracts.chat.mock.app as mock_app
from contracts.chat.appeals import AppealStatus

MODERATOR = {"X-Mock-Role": "moderator", "X-Mock-User-Id": "mod-1"}
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


# --- how the time left reads -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hours", "words", "urgent"),
    [
        (60, "about 60 hours left", False),
        (12.2, "about 12 hours left", False),
        (11, "about 11 hours left", True),
        (1, "about 1 hour left", True),
        (0.4, "less than an hour left", True),
        (-1, "the 72 hours are over", True),
    ],
)
def test_the_time_left_is_in_plain_words(hours, words, urgent):
    assert time_left(NOW + timedelta(hours=hours), NOW) == (words, urgent)


# --- the fixture source ------------------------------------------------------------------------


def test_the_sample_appeals_are_valid_and_least_time_first_on_the_page():
    source = FixtureAppealSource()
    rows = [
        appeals_ui._to_row(i) for i in sorted(source.fetch_open(), key=lambda i: i.quarantine_until)
    ]

    assert len(rows) == 2
    assert rows[0].urgent and not rows[1].urgent
    assert rows[0].is_voice and rows[0].transcript
    assert rows[1].kind == "Blocked" and rows[1].has_pivot


def test_deciding_a_sample_appeal_removes_it_and_a_second_try_is_a_conflict():
    source = FixtureAppealSource()
    first = source.fetch_open()[0].appeal.id

    out = source.resolve(first, "overturned", "fine")

    assert out.appeal.status is AppealStatus.OVERTURNED and out.message_status == "sent"
    assert first not in {i.appeal.id for i in source.fetch_open()}
    with pytest.raises(ReviewConflict):
        source.resolve(first, "upheld", None)


def test_upholding_keeps_the_message_as_it_was():
    source = FixtureAppealSource()
    blocked = next(i for i in source.fetch_open() if i.message.latest_event.action.value == "BLOCK")
    assert source.resolve(blocked.appeal.id, "upheld", None).message_status == "blocked"


def test_a_fixture_environment_gives_the_sample_source():
    assert isinstance(build_appeal_source_from_env({}), FixtureAppealSource)


def test_a_gateway_environment_reuses_the_review_queues_connection():
    source = build_appeal_source_from_env(
        {
            "CONSOLE_SOURCE": "gateway",
            "CONSOLE_GATEWAY_URL": "http://g",
            "CONSOLE_GATEWAY_TOKEN": "t",
        }
    )
    assert isinstance(source, GatewayAppealSource) and "http://g" in source.label


# --- the gateway source, through the chat mock -------------------------------------------------


@pytest.fixture
def mock():
    for store in (mock_app._messages, mock_app._message_seq, mock_app._events):
        store.clear()
    mock_app._appeals.clear()
    mock_app._appeal_seq.clear()
    mock_app._quarantine_from.clear()
    with TestClient(mock_app.app) as client:
        yield client


def _source(client) -> GatewayAppealSource:
    return GatewayAppealSource(
        GatewayQueueSource("http://mock", "token", client=client, headers=MODERATOR)
    )


def _appealed_block(client) -> str:
    """A message the mock's classifier blocks, then appealed by its sender. Returns its id."""
    sender = {"X-Mock-User-Id": "lakshmi"}
    body = {
        "client_msg_id": str(uuid.uuid4()),
        "target_type": "circle",
        "target_id": str(uuid.uuid4()),
        "kind": "text",
        "text": "this will block",
    }
    message_id = client.post("/messages", json=body, headers=sender).json()["id"]
    made = client.post(
        f"/messages/{message_id}/appeal", json={"reason": "I meant no harm"}, headers=sender
    )
    assert made.status_code == 201
    return message_id


def test_the_gateway_source_lists_open_appeals_and_the_page_shows_them(mock):
    message_id = _appealed_block(mock)

    (item,) = _source(mock).fetch_open()
    row = appeals_ui._to_row(item)

    assert str(item.message.message_id) == message_id
    assert row.appeal_reason == "I meant no harm" and row.kind == "Blocked"
    assert row.left.startswith("about 7") and not row.urgent


def test_deciding_through_the_gateway_source_empties_the_list_and_a_repeat_conflicts(mock):
    _appealed_block(mock)
    source = _source(mock)
    (item,) = source.fetch_open()

    out = source.resolve(item.appeal.id, "overturned", "Fine.")

    assert out.message_status == "sent" and out.appeal.resolution_note == "Fine."
    assert source.fetch_open() == []
    with pytest.raises(ReviewConflict):
        source.resolve(item.appeal.id, "upheld", None)


def test_a_refused_account_gets_words_not_a_traceback():
    import httpx

    transport = httpx.MockTransport(lambda request: httpx.Response(403, json={"detail": "no"}))
    source = GatewayAppealSource(
        GatewayQueueSource(
            "http://g", "t", client=httpx.Client(transport=transport, base_url="http://g")
        )
    )
    with pytest.raises(SourceError, match="not a moderator"):
        source.fetch_open()


def test_the_requests_follow_the_contract():
    import httpx

    sent = []

    def handler(request):
        sent.append((request.method, request.url.path, dict(request.url.params), request.content))
        if request.method == "GET":
            return httpx.Response(200, json={"items": [], "next_cursor": None})
        return httpx.Response(404, json={"detail": "gone"})

    http = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://g")
    source = GatewayAppealSource(GatewayQueueSource("http://g", "t", client=http))
    assert source.fetch_open() == []
    with pytest.raises(SourceError):
        source.resolve(uuid.UUID(int=1), "upheld", " why ")

    assert sent[0][:2] == ("GET", "/moderation/appeals") and sent[0][2]["status"] == "open"
    assert sent[1][1] == f"/moderation/appeals/{uuid.UUID(int=1)}/resolve"
    body = json.loads(sent[1][3])
    assert body["outcome"] == "upheld" and body["note"] == " why "


def test_following_the_cursor_to_the_end_and_refusing_a_loop():
    import httpx

    pages = {None: {"items": [], "next_cursor": "a"}, "a": {"items": [], "next_cursor": "a"}}
    http = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json=pages[r.url.params.get("cursor")])
        ),
        base_url="http://g",
    )
    with pytest.raises(SourceError, match="same page twice"):
        GatewayAppealSource(GatewayQueueSource("http://g", "t", client=http)).fetch_open()


# --- the page ----------------------------------------------------------------------------------


@pytest.fixture
def state():
    set_source(FixtureAppealSource())
    s = appeals_ui.AppealsState(_reflex_internal_init=True)
    s.load()
    yield s
    set_source(None)


def test_the_page_lists_the_appeals_with_the_least_time_first(state):
    assert state.rows[0].urgent and not state.rows[1].urgent


def test_choosing_an_appeal_twice_closes_it_again_and_clears_the_note(state):
    first = state.rows[0].id
    state.select(first)
    state.set_note("x")
    assert state.selected_id == first
    state.select(first)
    assert state.selected_id == "" and state.note == ""


def test_overturning_sends_the_message_and_says_so(state):
    row = state.rows[0]
    state.select(row.id)
    state.set_note("Looks fine to me")

    import asyncio

    async def run():
        return [step async for step in state.send_it()]

    asyncio.run(run())

    assert len(state.rows) == 1 and state.selected_id == "" and not state.busy
    assert state.banner == f"{row.appellant}'s message was sent, and they were told."
    assert not state.banner_is_error


def test_upholding_says_it_stays_as_it_was(state):
    row = next(r for r in state.rows if r.kind == "Blocked")
    state.select(row.id)

    import asyncio

    async def run():
        return [step async for step in state.keep_it()]

    asyncio.run(run())

    assert state.banner == f"{row.appellant}'s message stays blocked, and they were told."


def test_an_appeal_someone_else_answered_is_a_calm_message_and_a_fresh_list(state):
    row = state.rows[0]
    state.select(row.id)
    state.rows = state.rows + []
    set_source_gone = FixtureAppealSource()
    set_source(set_source_gone)  # a different instance has none of these ids

    import asyncio

    async def run():
        return [step async for step in state.send_it()]

    asyncio.run(run())

    assert state.banner_is_error and "Someone else answered" in state.banner
    assert len(state.rows) == 2, "refreshed from the source"


# --- layout ------------------------------------------------------------------------------------


def test_the_page_is_in_the_navigation_and_is_the_current_one():
    assert ("Appeals", appeals_ui.APPEALS_ROUTE) in ui.NAV
    text = str(appeals_ui.appeals_page().render())
    assert '"aria-current":"page"' in text
    assert "Send the message" in text and "Keep it" in text


def test_the_review_queue_shows_how_long_a_hold_is_kept():
    text = str(queue.queue_row(queue.State.rows[0]).render())
    assert "time_left" in text


def test_the_fixture_queue_rows_carry_the_time_left():
    row = queue._to_row(FixtureQueueSource().fetch_queue().items[0])
    assert row.time_left and isinstance(row.time_urgent, bool)


def test_an_open_appeal_past_72_hours_says_the_original_is_kept():
    item = FixtureAppealSource().fetch_open()[0]
    old = item.model_copy(update={"quarantine_until": datetime.now(UTC) - timedelta(hours=5)})
    row = appeals_ui._to_row(old)
    assert row.left == "kept while this appeal is open" and not row.urgent


def test_a_moderator_deciding_their_own_appeal_is_told_who_can(mock):
    _appealed_block(mock)
    herself = {"X-Mock-Role": "moderator", "X-Mock-User-Id": "lakshmi"}
    source = GatewayAppealSource(
        GatewayQueueSource("http://mock", "token", client=mock, headers=herself)
    )
    (item,) = source.fetch_open()

    with pytest.raises(SourceError, match="your own appeal. Another moderator or admin"):
        source.resolve(item.appeal.id, "overturned", None)


def test_the_queue_row_counts_from_the_servers_time_not_the_latest_event():
    item = FixtureQueueSource().fetch_queue().items[0]
    now = datetime.now(UTC)
    fresh_event = item.latest_event.model_copy(update={"created_at": now})
    upheld = item.model_copy(
        update={"latest_event": fresh_event, "quarantine_until": now + timedelta(hours=9)}
    )
    row = queue._to_row(upheld)
    assert row.time_left == "about 9 hours left" and row.time_urgent


def test_a_queue_row_without_the_servers_time_does_not_guess():
    item = FixtureQueueSource().fetch_queue().items[0]
    row = queue._to_row(item.model_copy(update={"quarantine_until": None}))
    assert row.time_left == "time left not known" and not row.time_urgent

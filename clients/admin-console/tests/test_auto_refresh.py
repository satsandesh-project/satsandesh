"""
The review queue refreshes itself (every REFRESH_MS while the page is open).

The rule these protect: a refresh must never change, under the moderator, the message
they are reading. A decision is always made on what was on screen, and if that is out
of date the source refuses it.
"""

from __future__ import annotations

import uuid

from admin_console import admin_console as console
from admin_console.source import FixtureQueueSource

from contracts.chat.moderation import ModerationReviewIn


def _loaded() -> tuple[console.State, FixtureQueueSource]:
    source = FixtureQueueSource()
    console.set_source(source)
    state = console.State()
    state.load_queue()
    return state, source


def _refresh(state: console.State, source: FixtureQueueSource) -> None:
    state._apply_auto(state._version, source.fetch_queue().items, "")


def _decide_elsewhere(source: FixtureQueueSource, message_id: str) -> None:
    source.review(uuid.UUID(message_id), release=True, body=ModerationReviewIn())


def test_a_decided_message_leaves_the_queue_on_its_own() -> None:
    state, source = _loaded()
    gone = state.rows[0].message_id
    _decide_elsewhere(source, gone)

    _refresh(state, source)

    assert gone not in [r.message_id for r in state.rows]
    assert state.changed == ""


def test_the_open_message_stays_and_the_moderator_is_told() -> None:
    state, source = _loaded()
    open_id = state.rows[1].message_id
    state.select(open_id)
    state.set_note("half written")
    _decide_elsewhere(source, open_id)

    _refresh(state, source)

    assert state.rows[1].message_id == open_id, "kept, in the same place"
    assert state.selected_id == open_id
    assert state.note == "half written"
    assert state.changed

    state.release()
    assert "Not applied" in state.banner
    assert open_id not in [r.message_id for r in state.rows]
    assert state.changed == ""


def test_going_back_drops_the_outdated_message() -> None:
    state, source = _loaded()
    open_id = state.rows[0].message_id
    state.select(open_id)
    _decide_elsewhere(source, open_id)
    _refresh(state, source)

    state.back_to_queue()

    assert open_id not in [r.message_id for r in state.rows]
    assert state.changed == ""


def test_a_failed_refresh_keeps_the_queue_and_warns_once() -> None:
    state, source = _loaded()
    rows = list(state.rows)

    state._apply_auto(state._version, None, "The gateway did not answer.")
    state._apply_auto(state._version, None, "The gateway did not answer.")

    assert state.rows == rows
    assert state.stale.count("The gateway did not answer.") == 1
    assert state.banner == "", "a decision's message is not buried under refresh warnings"

    _refresh(state, source)
    assert state.stale == ""


def test_a_fetch_overtaken_by_a_decision_is_thrown_away() -> None:
    state, source = _loaded()
    version = state._version
    before = source.fetch_queue().items
    state.select(state.rows[0].message_id)
    decided = state.selected_id
    state.release()

    state._apply_auto(version, before, "")

    assert decided not in [r.message_id for r in state.rows]


def test_the_queue_page_has_the_timer() -> None:
    page = str(console.index())
    assert str(console.REFRESH_MS) in page


def test_the_rate_is_fetched_with_the_queue_only_when_messages_come_or_go() -> None:
    state, source = _loaded()

    _, moved, tile = console._fetch_for_refresh(state._seen)
    assert (moved, tile) == (False, None)

    _decide_elsewhere(source, state.rows[0].message_id)
    _, moved, tile = console._fetch_for_refresh(state._seen)
    assert moved
    assert tile is not None


def test_applying_a_refresh_asks_the_gateway_nothing() -> None:
    """It runs holding the state lock, where a slow request would delay a tap."""
    state, source = _loaded()
    _decide_elsewhere(source, state.rows[0].message_id)
    items, moved, tile = console._fetch_for_refresh(state._seen)
    console.set_source(None)  # any request from here on would raise

    state._apply_auto(state._version, items, "", moved, tile)

    assert len(state.rows) == len(items)

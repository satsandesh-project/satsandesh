"""The "not a problem" button and the false-hold tile, over the fixtures and the chat mock."""

import uuid

from admin_console import admin_console
from admin_console import exemplars as examples
from admin_console.org import ui
from admin_console.source import FixtureQueueSource, GatewayQueueSource
from fastapi.testclient import TestClient

import contracts.chat.mock.app as mock_app
from contracts.chat.mock import exemplars as mock_exemplars


def _state(source):
    admin_console.set_source(source)
    state = admin_console.State(_reflex_internal_init=True)
    state.load_queue()
    return state


def test_the_button_saves_an_exemplar_releases_and_updates_the_tile():
    mock_app._messages.clear()
    mock_app._message_seq.clear()
    mock_app._events.clear()
    mock_exemplars.reset()
    with TestClient(mock_app.app) as client:
        client.post(
            "/messages",
            headers={"X-Mock-User-Id": "mock-user-1"},
            json={
                "client_msg_id": str(uuid.uuid4()),
                "target_type": "user",
                "target_id": str(uuid.uuid4()),
                "kind": "text",
                "text": "hold my ego",
            },
        )
        source = GatewayQueueSource(
            "http://testserver", "t", headers={"X-Mock-Role": "moderator"}, client=client
        )
        state = _state(source)
        assert state.false_hold == "—"

        state.select(state.rows[0].message_id)
        state.not_a_problem()

        assert state.rows == [] and "will not hold this sentence again" in state.banner
        assert state.false_hold == "100%" and "1 of 1" in state.false_hold_detail
        assert len(mock_exemplars._exemplars) == 1


def test_a_refused_exemplar_releases_nothing():
    state = _state(FixtureQueueSource())
    before = len(state.rows)
    state.select(state.rows[0].message_id)
    state.selected_id = state.rows[0].message_id
    admin_console._source._items.clear()

    state.not_a_problem()

    assert "Not applied" in state.banner and len(state.rows) == before


def _examples_state():
    state = examples.ExamplesState(_reflex_internal_init=True)
    state.open_page()
    return state


def test_switching_off_asks_first_and_shows_it_as_off():
    source = FixtureQueueSource()
    admin_console.set_source(source)
    with_pivot = next(i for i in source.fetch_queue().items if i.pivot_text_en)
    source.add_exemplar(with_pivot.message_id)
    state = _examples_state()
    (row,) = state.rows
    assert row.active and row.text == with_pivot.pivot_text_en

    state.switch_off()  # nothing was asked yet
    assert state.rows[0].active
    state.ask(row.id)
    state.cancel()
    state.switch_off()
    assert state.rows[0].active

    state.ask(row.id)
    state.switch_off()
    assert not state.rows[0].active and "Switched off" in state.banner


def test_the_page_lists_and_switches_off_over_the_mock():
    mock_app._messages.clear()
    mock_app._message_seq.clear()
    mock_app._events.clear()
    mock_exemplars.reset()
    with TestClient(mock_app.app) as client:
        client.post(
            "/messages",
            headers={"X-Mock-User-Id": "mock-user-1"},
            json={
                "client_msg_id": str(uuid.uuid4()),
                "target_type": "user",
                "target_id": str(uuid.uuid4()),
                "kind": "text",
                "text": "hold my ego",
            },
        )
        source = GatewayQueueSource(
            "http://testserver", "t", headers={"X-Mock-Role": "moderator"}, client=client
        )
        admin_console.set_source(source)
        source.add_exemplar(source.fetch_queue().items[0].message_id)
        state = _examples_state()
        state.ask(state.rows[0].id)
        state.switch_off()

        assert [r.active for r in state.rows] == [False]
        assert not mock_exemplars._exemplars[uuid.UUID(state.rows[0].id)].active


def test_the_page_is_in_the_navigation_and_builds():
    assert ("Examples", examples.ROUTE) in ui.NAV
    assert examples.examples_page() is not None

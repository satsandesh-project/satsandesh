"""The "not a problem" button and the false-hold tile, over the fixtures and the chat mock."""

import uuid

from admin_console import admin_console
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

        assert state.rows == [] and "will not hold again" in state.banner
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

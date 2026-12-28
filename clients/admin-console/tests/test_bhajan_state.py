"""
The review queue's "Bhajan suggestions" section: what the organiser sees and what a click does.

Handlers are called directly (Reflex allows State under pytest, as test_console_state.py notes),
over FixtureBhajanSource. Asserted: suggestions and sessions load, a pasted link is shown as a
link, Decline settles one, Add sends the two chosen files under the name shown, and wrong files
or a missing session say why and send nothing.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from admin_console.bhajan import source as bhajan_source
from admin_console.bhajan.ui import BhajanState

FIXTURES = Path(__file__).resolve().parents[3] / "services/gateway/tests/fixtures/chat"


class FakeUpload:
    def __init__(self, name: str, data: bytes) -> None:
        self.name = name
        self._data = data

    async def read(self) -> bytes:
        return self._data


def _files() -> list[FakeUpload]:
    lyrics = (FIXTURES / "karaoke_song_create.json").read_bytes()
    return [FakeUpload("lyrics.json", lyrics), FakeUpload("recording.mp3", b"ID3 audio")]


def _run(handler) -> None:
    async def drain() -> None:
        async for _ in handler:
            pass

    asyncio.run(drain())


@pytest.fixture
def source():
    fresh = bhajan_source.FixtureBhajanSource()
    bhajan_source.set_source(fresh)
    yield fresh
    bhajan_source.set_source(None)


@pytest.fixture
def state(source) -> BhajanState:
    s = BhajanState()
    s.load()
    return s


def test_suggestions_and_upcoming_sessions_load_with_links_marked(state) -> None:
    assert [r.title for r in state.suggestions] == ["Achyutam Keshavam", "Om Jai Jagdish Hare"]
    first = state.suggestions[0]
    assert first.by == "Kamla" and first.when.endswith("IST") and first.has_note
    assert [p.is_link for p in first.note] == [False, True]
    assert state.suggestions[1].has_note is False
    assert len(state.session_labels) == 2 and state.session_labels[0].startswith("Sunday")


def test_opening_add_fills_in_the_suggestions_name_and_the_soonest_session(state) -> None:
    state.open_add(state.suggestions[0].id)
    assert state.song_title == "Achyutam Keshavam"
    assert state.session_label == state.session_labels[0]


def test_decline_settles_the_suggestion(state, source) -> None:
    gone = state.suggestions[1].id
    state.decline(gone)
    assert gone not in {r.id for r in state.suggestions}
    assert state.message_is_error is False and "Declined" in state.message


def test_add_sends_both_files_under_the_name_shown(state, source) -> None:
    suggestion = state.suggestions[0].id
    state.open_add(suggestion)
    state.set_song_title("Achyutam Keshavam (slow)")
    state.set_session_label(state.session_labels[1])

    _run(state.add_selected(_files()))

    assert source.added == [("Achyutam Keshavam (slow)", state.session_ids[1])]
    assert suggestion not in {r.id for r in state.suggestions}
    assert state.open_id == "" and state.busy is False
    assert state.message_is_error is False and "Thursday bhajans" in state.message


def test_wrong_files_say_why_and_send_nothing(state, source) -> None:
    state.open_add(state.suggestions[0].id)
    _run(state.add_selected([FakeUpload("lyrics.json", json.dumps({}).encode())]))
    assert source.added == [] and state.message_is_error
    assert "Choose two files together" in state.message
    assert state.open_id != "", "the form stays open to try again"


def test_a_missing_session_or_name_is_said_before_reading_files(state, source) -> None:
    state.open_add(state.suggestions[0].id)
    state.set_session_label("")
    _run(state.add_selected(_files()))
    assert state.message == "Choose the bhajan session to add it to."

    state.set_session_label(state.session_labels[0])
    state.set_song_title("   ")
    _run(state.add_selected(_files()))
    assert state.message == "The song needs a name." and source.added == []


def test_after_the_song_is_saved_a_failure_closes_the_panel_so_add_cannot_save_it_twice(
    state, source
) -> None:
    suggestion = state.suggestions[0].id
    state.open_add(suggestion)
    source.sessions.pop(state.session_ids[0])  # the session went away after the page loaded

    _run(state.add_selected(_files()))

    assert state.open_id == "" and state.busy is False
    assert state.message_is_error is True
    assert "Do not press Add again" in state.message and "/sing-admin" in state.message

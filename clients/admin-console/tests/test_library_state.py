"""The library page's state: what loads, what a press does, and that the page builds.

Handlers are called directly (Reflex allows State under pytest), over the sample source, and over
the gateway source driving the chat mock where what was sent matters.
"""

from __future__ import annotations

import asyncio

import pytest
from admin_console.library import source as library_source
from admin_console.library.page import library_page
from admin_console.library.state import PREVIEW_LIMIT, LibraryState
from fastapi.testclient import TestClient

import contracts.chat.mock.app as mock_app
import contracts.chat.mock.karaoke as mock_karaoke
import contracts.chat.mock.library as mock_library


class FakeUpload:
    def __init__(self, name: str, data: bytes) -> None:
        self.name, self._data = name, data

    async def read(self) -> bytes:
        return self._data


class Spy:
    def __init__(self) -> None:
        self.client = TestClient(mock_app.app)
        self.calls: list[tuple[str, str]] = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url))
        return self.client.request(method, url, **kwargs)


def _run(handler) -> None:
    async def drain() -> None:
        async for _ in handler:
            pass

    asyncio.run(drain())


@pytest.fixture
def source():
    fresh = library_source.SampleLibrarySource()
    library_source.set_source(fresh)
    yield fresh
    library_source.set_source(None)


@pytest.fixture
def spy():
    mock_library.reset()
    mock_karaoke.reset()
    spy = Spy()
    library_source.set_source(
        library_source.GatewayLibrarySource(
            "http://mock", "secret-token", client=spy, headers={"X-Mock-Role": "admin"}
        )
    )
    yield spy
    library_source.set_source(None)
    mock_library.reset()
    mock_karaoke.reset()


def _loaded() -> LibraryState:
    state = LibraryState()
    state.load()
    return state


def _add(state, name="lamp.png", data=b"png", kind="image", **titles) -> None:
    state.kind, state.category = kind, "Festivals"
    state.title_en = titles.get("en", "Lamp")
    _run(state.add([FakeUpload(name, data)]))


def test_load_fills_items_and_songs(source) -> None:
    state = _loaded()
    assert sorted(item.kind for item in state.items) == ["bhajan", "greeting", "image"]
    assert [song.title for song in state.songs] == ["Daya Karo"]
    bhajan = next(item for item in state.items if item.kind == "bhajan")
    assert state.previews[bhajan.id] == "Daya Karo" and state.preview_kinds[bhajan.id] == "note"
    assert state.error == ""


def test_a_good_file_is_added_and_shown(source) -> None:
    state = _loaded()
    _add(state)
    item = state.items[0]
    assert item.heading == "Lamp" and item.approved is False
    assert state.previews[item.id].startswith("data:image/png;base64,")
    assert state.title_en == "" and state.busy is False and state.error == ""


def test_a_bad_type_says_why_and_sends_nothing(spy) -> None:
    state = _loaded()
    spy.calls.clear()
    _add(state, "leaflet.pdf", b"%PDF")
    assert "JPEG, PNG or WebP" in state.error and spy.calls == []
    assert state.title_en == "Lamp", "the form keeps what was typed"
    assert "secret-token" not in state.error


def test_a_bhajan_is_added_without_a_file(source) -> None:
    state = _loaded()
    state.kind, state.title_en, state.category = "bhajan", "Daya Karo", "Bhajans"
    _run(state.add_bhajan())
    assert "Choose the bhajan" in state.error
    state.song_id = state.songs[0].id
    _run(state.add_bhajan())
    assert state.error == "" and len(state.items) == 4
    assert state.items[0].kind == "bhajan" and state.items[0].media_ref == ""


def test_approve_and_withdraw_flip_approved(source) -> None:
    state = _loaded()
    item_id = state.items[0].id
    state.approve(item_id)
    assert state.items[0].approved is True
    state.withdraw(item_id)
    assert state.items[0].approved is False


def test_saving_titles_keeps_a_language_not_in_the_form(source) -> None:
    titles = {"te": "దీపం", "hi": "दीपक", "en": "Lamp", "ta": "விளக்கு"}
    made = source.create_item(
        "image", titles, "Festivals", media_bytes=b"png", content_type="image/png"
    )
    state = _loaded()
    state.start_edit(made.id)
    state.edit_te = "జ్యోతి"
    state.save_titles()
    saved = next(item for item in source.list_items() if item.id == made.id)
    assert saved.titles == {**titles, "te": "జ్యోతి"}
    assert state.edit_id == "" and state.error == ""


def test_an_audio_preview_is_built(spy) -> None:
    state = _loaded()
    _add(state, "hello.mp3", b"ID3", kind="greeting")
    item = state.items[0]
    assert state.preview_kinds[item.id] == "audio"
    assert state.previews[item.id].startswith("data:audio/mpeg;base64,")
    spy.calls.clear()
    state.load()
    assert not any("/library/media/" in url for _, url in spy.calls), "kept, not fetched again"


def test_a_preview_over_two_megabytes_is_skipped(source) -> None:
    state = _loaded()
    _add(state, "long.mp3", b"x" * (PREVIEW_LIMIT + 1), kind="greeting")
    item = state.items[0]
    assert state.previews[item.id] == "preview too large"
    assert state.preview_kinds[item.id] == "note"


def test_the_page_builds_with_its_form_and_nav_entry(source) -> None:
    rendered = str(library_page().render())
    for words in ("Add item", "Waiting for approval", "Approved", "/library"):
        assert words in rendered


def test_a_picture_over_two_megabytes_is_not_embedded(source) -> None:
    state = _loaded()
    _add(state, "poster.png", b"x" * (PREVIEW_LIMIT + 1))
    item = state.items[0]
    assert item.kind == "image" and state.previews[item.id] == "preview too large"
    assert state.preview_kinds[item.id] == "note"


def test_the_page_says_it_is_showing_sample_data(source) -> None:
    assert _loaded().source_label == library_source.SampleLibrarySource.label
    assert "source_label" in str(library_page().render())

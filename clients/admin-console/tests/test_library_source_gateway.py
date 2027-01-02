"""The library's gateway source, driving the chat mock's routes through an in-process client."""

from __future__ import annotations

import pytest
from admin_console.library.source import MAX_BYTES, GatewayLibrarySource, LibraryError
from fastapi.testclient import TestClient

import contracts.chat.mock.app as mock_app
import contracts.chat.mock.karaoke as mock_karaoke
import contracts.chat.mock.library as mock_library

ADMIN = {"X-Mock-Role": "admin", "X-Mock-User-Id": "admin-1"}
PNG = {"media_bytes": b"png bytes", "content_type": "image/png"}


class Spy:
    """Passes each request to the mock and remembers it."""

    def __init__(self) -> None:
        self.client = TestClient(mock_app.app)
        self.calls: list[tuple[str, str, dict]] = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.client.request(method, url, **kwargs)

    def paths(self) -> list[tuple[str, str]]:
        return [(method, url) for method, url, _ in self.calls]


@pytest.fixture
def spy():
    mock_library.reset()
    mock_karaoke.reset()
    yield Spy()
    mock_library.reset()
    mock_karaoke.reset()


@pytest.fixture
def library(spy) -> GatewayLibrarySource:
    return GatewayLibrarySource("http://mock", "token", client=spy, headers=ADMIN)


def test_an_image_is_uploaded_first_and_then_added(library, spy) -> None:
    item = library.create_item("image", {"en": "Lamp"}, "Festivals", **PNG)
    assert spy.paths() == [("POST", "/admin/library/media"), ("POST", "/admin/library")]
    upload, create = spy.calls
    assert upload[2]["content"] == b"png bytes"
    assert upload[2]["headers"]["Content-Type"] == "image/png"
    assert create[2]["json"]["media_ref"] == item.media_ref != "library:pending"
    assert item.approved is False


def test_a_bhajan_uploads_nothing(library, spy) -> None:
    item = library.create_item("bhajan", {"en": "Daya Karo"}, "Bhajans", karaoke_song_id="s1")
    assert spy.paths() == [("POST", "/admin/library")]
    assert item.karaoke_song_id == "s1" and item.media_ref is None


def test_a_title_edit_reads_the_item_and_sends_every_language(library, spy) -> None:
    titles = {"te": "దీపం", "hi": "दीपक", "en": "Lamp", "ta": "விளக்கு"}
    item = library.create_item("image", titles, "Festivals", **PNG)
    spy.calls.clear()
    changed = library.patch_item(item.id, titles={"te": "జ్యోతి"})
    path = f"/admin/library/{item.id}"
    assert spy.paths() == [("GET", "/admin/library"), ("PATCH", path)]
    wanted = {**titles, "te": "జ్యోతి"}
    assert spy.calls[1][2]["json"]["titles"] == wanted == changed.titles


def test_approving_sends_no_titles_and_can_be_withdrawn(library, spy) -> None:
    item = library.create_item("image", {"en": "Lamp"}, "Festivals", **PNG)
    assert library.patch_item(item.id, approved=True).approved_by == "admin-1"
    assert "titles" not in spy.calls[-1][2]["json"]
    assert library.patch_item(item.id, approved=False).approved_by is None
    with pytest.raises(LibraryError, match="does not exist"):
        library.patch_item("nothing", approved=True)


def test_media_comes_back_with_its_type(library) -> None:
    item = library.create_item("image", {"en": "Lamp"}, "Festivals", **PNG)
    assert library.fetch_media(item.media_ref) == (b"png bytes", "image/png")


def test_the_karaoke_songs_are_listed(library, spy) -> None:
    song = {
        "title": "Daya Karo",
        "language": "hi",
        "duration_s": 30,
        "lines": [{"t": 0, "phase": "lead", "text": "दया करो"}],
    }
    assert spy.client.post("/karaoke/songs", json=song, headers=ADMIN).status_code == 201
    assert [s.title for s in library.list_karaoke_songs()] == ["Daya Karo"]


@pytest.mark.parametrize(
    "data,content_type",
    [(b"x" * (MAX_BYTES + 1), "image/png"), (b"%PDF", "application/pdf")],
    ids=["too-big", "wrong-type"],
)
def test_a_bad_file_makes_no_gateway_call(library, spy, data, content_type) -> None:
    with pytest.raises(LibraryError):
        library.create_item(
            "greeting", {"en": "Hi"}, "Daily", media_bytes=data, content_type=content_type
        )
    assert spy.calls == []


def test_a_refusal_from_the_gateway_is_said_plainly(spy) -> None:
    moderator = {"X-Mock-Role": "moderator"}
    library = GatewayLibrarySource("http://mock", "token", client=spy, headers=moderator)
    with pytest.raises(LibraryError, match="not an admin"):
        library.list_items()

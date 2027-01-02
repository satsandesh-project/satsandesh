"""The library's sample source (the default), and the checks made before anything is sent."""

from __future__ import annotations

import pytest
from admin_console.library.source import (
    MAX_BYTES,
    LibraryError,
    SampleLibrarySource,
    validate_upload,
)

from contracts.chat.library import LibraryKind

PNG = {"media_bytes": b"png bytes", "content_type": "image/png"}


@pytest.fixture
def library() -> SampleLibrarySource:
    return SampleLibrarySource()


def _image(library, titles=None, **file):
    return library.create_item("image", titles or {"en": "Lamp"}, "Festivals", **(file or PNG))


def test_it_lists_one_item_of_each_kind(library) -> None:
    kinds = [item.kind for item in library.list_items()]
    assert sorted(kinds) == sorted(LibraryKind)


def test_a_new_image_is_unapproved_and_listed_first(library) -> None:
    item = _image(library)
    assert item.approved is False and item.approved_by is None
    assert library.list_items()[0].id == item.id
    assert library.fetch_media(item.media_ref) == (b"png bytes", "image/png")


def test_a_bhajan_needs_a_song_id_and_no_file(library) -> None:
    song = library.list_karaoke_songs()[0]
    item = library.create_item("bhajan", {"hi": "दया करो"}, "Bhajans", karaoke_song_id=song.id)
    assert item.karaoke_song_id == song.id and item.media_ref is None
    with pytest.raises(LibraryError, match="not a file"):
        library.create_item("bhajan", {"en": "X"}, "Bhajans", karaoke_song_id=song.id, **PNG)


def test_editing_one_title_keeps_the_other_languages(library) -> None:
    titles = {"te": "దీపం", "hi": "दीपक", "en": "Lamp", "ta": "விளக்கு"}
    item = _image(library, titles)
    changed = library.patch_item(item.id, titles={"te": "జ్యోతి"})
    assert changed.titles == {**titles, "te": "జ్యోతి"}


def test_an_item_is_approved_and_withdrawn(library) -> None:
    item = _image(library)
    approved = library.patch_item(item.id, approved=True)
    assert approved.approved is True and approved.approved_by
    assert approved.titles == item.titles
    withdrawn = library.patch_item(item.id, approved=False)
    assert withdrawn.approved is False and withdrawn.approved_by is None


def test_an_image_item_refuses_audio_and_a_greeting_takes_either(library) -> None:
    audio = {"media_bytes": b"mp3", "content_type": "audio/mpeg"}
    with pytest.raises(LibraryError, match="needs a picture"):
        _image(library, **audio)
    for file in (audio, PNG):
        item = library.create_item("greeting", {"en": "Namaste"}, "Daily", **file)
        assert library.fetch_media(item.media_ref)[1] == file["content_type"]


@pytest.mark.parametrize(
    "file,words",
    [
        ({"media_bytes": b"x" * (MAX_BYTES + 1), "content_type": "image/png"}, "limit is 5 MB"),
        ({"media_bytes": b"%PDF", "content_type": "application/pdf"}, "JPEG, PNG or WebP"),
        ({"media_bytes": b"", "content_type": "image/png"}, "empty"),
    ],
)
def test_a_bad_file_is_refused_in_plain_words(library, file, words) -> None:
    before = library.list_items()
    with pytest.raises(LibraryError, match=words):
        library.create_item("greeting", {"en": "Namaste"}, "Daily", **file)
    assert library.list_items() == before


def test_a_file_of_exactly_the_limit_is_accepted() -> None:
    assert validate_upload("IMAGE/PNG; charset=binary", MAX_BYTES) == "image/png"

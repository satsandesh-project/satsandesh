"""tools/bhajan_sync.py, without the model: reading lyrics and placing the sing-back lines."""

import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "bhajan_sync", Path(__file__).parents[1] / "tools" / "bhajan_sync.py"
)
sync = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sync)


def lead(t, end, text="om om"):
    words = [{"t": t, "e": t + 1}, {"t": t + 1, "e": end}]
    return {"t": t, "end": end, "phase": "lead", "text": text, "words": words}


def test_lyrics_are_read_with_their_start_times():
    text = "# a note\n0:01.5 Om Namah Shivaya\n\n1:12 Hara Hara ।\n"
    assert sync.parse_lyrics(text) == [(1.5, "Om Namah Shivaya"), (72.0, "Hara Hara")]


@pytest.mark.parametrize("text", ["", "Om Namah Shivaya", "0:10 a\n0:05 b", "0:10 ।"])
def test_bad_lyrics_are_refused(text):
    with pytest.raises(ValueError):
        sync.parse_lyrics(text)


def test_each_line_is_listened_for_in_its_own_half():
    assert sync.windows([1.0, 13.0], 30.0) == [(0.3, 7.5), (12.3, 30.0)]


def test_every_lead_line_is_followed_by_the_same_words_in_the_pause():
    out = sync.add_sing_back([lead(1.0, 6.0), lead(13.0, 18.0)], 30.0)
    assert [(x["phase"], x["t"]) for x in out] == [
        ("lead", 1.0),
        ("you", 7.0),
        ("lead", 13.0),
        ("you", 18.3),
    ]
    assert out[1]["text"] == out[0]["text"]
    assert out[1]["words"][0] == {"t": 7.0, "e": 8.0}  # the lead's flow, six seconds later
    assert all(a["end"] <= b["t"] for a, b in zip(out, out[1:], strict=False))


def test_no_sing_back_after_a_last_line_that_ends_the_recording():
    out = sync.add_sing_back([lead(1.0, 6.0)], 7.0)
    assert [x["phase"] for x in out] == ["lead"]

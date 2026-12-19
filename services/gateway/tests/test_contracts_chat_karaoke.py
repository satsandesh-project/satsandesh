"""Bhajan karaoke contract (contracts/chat/karaoke.py): golden fixtures, and the rules a song, a
session and a suggestion must follow before anything is stored."""

import json
from datetime import datetime
from pathlib import Path

import pytest
from contracts.chat.karaoke import (
    SONG_GAP_SECONDS,
    KaraokeSessionCreate,
    KaraokeSessionOut,
    LyricLine,
    SessionSongAdd,
    SongCreate,
    SongOut,
    SongUpdate,
    SuggestionCreate,
    SuggestionDecision,
    SuggestionOut,
    WordTime,
    session_timeline,
)
from pydantic import BaseModel, ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"

MODELS_BY_FIXTURE: dict[str, type[BaseModel]] = {
    "karaoke_song_create.json": SongCreate,
    "karaoke_song_out.json": SongOut,
    "karaoke_song_update.json": SongUpdate,
    "karaoke_session_create.json": KaraokeSessionCreate,
    "karaoke_session_song_add.json": SessionSongAdd,
    "karaoke_session_out.json": KaraokeSessionOut,
    "karaoke_suggestion_create.json": SuggestionCreate,
    "karaoke_suggestion_out.json": SuggestionOut,
}


@pytest.mark.parametrize("filename,model_cls", MODELS_BY_FIXTURE.items())
def test_golden_fixture_parses_and_round_trips(filename, model_cls) -> None:
    raw = json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))
    assert model_cls.model_validate(raw).model_dump(mode="json") == raw


def _line(**over) -> dict:
    return {"t": 1.0, "phase": "lead", "text": "राधे गोविंदा", **over}


def _song(**over) -> dict:
    return {
        "title": "Radhe Govinda",
        "language": "hi",
        "duration_s": 60,
        "lines": [_line()],
        **over,
    }


def test_words_must_match_the_words_of_the_line() -> None:
    LyricLine.model_validate(_line(words=[{"t": 1, "e": 2}, {"t": 2, "e": 3}]))
    with pytest.raises(ValidationError):
        LyricLine.model_validate(_line(words=[{"t": 1, "e": 2}]))


def test_a_line_or_a_word_cannot_end_before_it_starts() -> None:
    with pytest.raises(ValidationError):
        LyricLine.model_validate(_line(end=0.5))
    with pytest.raises(ValidationError):
        WordTime(t=3, e=2)


def test_a_line_is_lead_or_you_and_has_text() -> None:
    with pytest.raises(ValidationError):
        LyricLine.model_validate(_line(phase="chorus"))
    with pytest.raises(ValidationError):
        LyricLine.model_validate(_line(text="   "))


def test_a_songs_lines_are_in_order_and_inside_the_song() -> None:
    SongCreate.model_validate(_song(lines=[_line(t=1), _line(t=2)]))
    with pytest.raises(ValidationError):
        SongCreate.model_validate(_song(lines=[_line(t=2), _line(t=1)]))
    with pytest.raises(ValidationError):
        SongCreate.model_validate(_song(duration_s=10, lines=[_line(t=10)]))


def test_a_songs_language_is_a_language_code() -> None:
    for good in ("hi", "te", "en", "kan"):
        SongCreate.model_validate(_song(language=good))
    for bad in ("Hindi", "HI", "h", ""):
        with pytest.raises(ValidationError):
            SongCreate.model_validate(_song(language=bad))


def test_a_session_needs_a_time_zone_and_at_least_one_song() -> None:
    base = {"title": "Evening", "start_at": "2026-12-13T19:00:00+05:30", "song_ids": ["s1"]}
    KaraokeSessionCreate.model_validate(base)
    with pytest.raises(ValidationError):
        KaraokeSessionCreate.model_validate({**base, "start_at": "2026-12-13T19:00:00"})
    with pytest.raises(ValidationError):
        KaraokeSessionCreate.model_validate({**base, "song_ids": []})


def test_songs_play_back_to_back_with_a_gap() -> None:
    offsets, total = session_timeline([100.0, 60.0, 30.0])
    assert offsets == [0.0, 100.0 + SONG_GAP_SECONDS, 160.0 + 2 * SONG_GAP_SECONDS]
    assert total == 190.0 + 2 * SONG_GAP_SECONDS
    assert session_timeline([42.0]) == ([0.0], 42.0)


def test_a_decision_is_accept_or_decline_never_pending() -> None:
    SuggestionDecision(status="accepted")
    SuggestionDecision(status="declined")
    with pytest.raises(ValidationError):
        SuggestionDecision(status="pending")


def test_a_suggestion_needs_a_title() -> None:
    assert SuggestionCreate(title="  Achyutam Keshavam ").title == "Achyutam Keshavam"
    with pytest.raises(ValidationError):
        SuggestionCreate(title="  ")


def test_the_session_fixture_carries_the_server_clock() -> None:
    raw = json.loads((FIXTURES_DIR / "karaoke_session_out.json").read_text(encoding="utf-8"))
    assert isinstance(KaraokeSessionOut.model_validate(raw).server_now, datetime)


def test_a_song_update_follows_the_same_rules_as_a_new_song() -> None:
    body = {k: v for k, v in _song().items() if k != "language"}
    assert SongUpdate.model_validate({**body, "title": "  Radhe  "}).title == "Radhe"
    with pytest.raises(ValidationError):
        SongUpdate.model_validate({**body, "lines": [_line(t=2), _line(t=1)]})
    with pytest.raises(ValidationError):
        SongUpdate.model_validate({**body, "duration_s": 10, "lines": [_line(t=10)]})
    with pytest.raises(ValidationError):
        SongUpdate.model_validate({**body, "lines": []})

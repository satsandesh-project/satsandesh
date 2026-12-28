"""
Bhajan suggestions: checking the chosen files, and the source behind the review-queue section.

The gateway source is driven through the chat mock's `/karaoke/*` routes with an in-process
client (the real request path, no socket), as test_org_source.py does for the org pages, so the
four calls behind **Add** are held to the contract's rules. Error wording, which the mock cannot
produce on demand, is checked with a hand-made transport.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from admin_console.bhajan.source import (
    BhajanFileError,
    FixtureBhajanSource,
    GatewayBhajanSource,
    SongSavedError,
    build_bhajan_source_from_env,
    note_parts,
    prepare_song,
)
from admin_console.source import SourceError
from fastapi.testclient import TestClient

import contracts.chat.mock.app as mock_app
import contracts.chat.mock.karaoke as mock_karaoke
from contracts.chat.karaoke import MAX_SONG_AUDIO_BYTES, SuggestionStatus

FIXTURES = Path(__file__).resolve().parents[3] / "services/gateway/tests/fixtures/chat"
ADMIN = {"X-Mock-Role": "admin", "X-Mock-User-Id": "admin-1"}


def _lyrics(**changes) -> bytes:
    raw = json.loads((FIXTURES / "karaoke_song_create.json").read_text(encoding="utf-8"))
    raw.update(changes)
    return json.dumps(raw).encode()


def _pair(title: str = "Achyutam Keshavam"):
    return prepare_song(title, [("bhajan.json", _lyrics()), ("bhajan.mp3", b"ID3 audio")])


# --- the chosen files ------------------------------------------------------------------------
def test_a_lyrics_file_and_a_recording_become_one_song_under_the_suggestions_name() -> None:
    prepared = prepare_song(
        "  Achyutam Keshavam ", [("Song.M4A", b"audio"), ("lyrics.json", _lyrics())]
    )

    assert prepared.song.title == "Achyutam Keshavam", "the name typed wins over the file's"
    assert prepared.audio == b"audio" and prepared.audio_type == "audio/mp4"
    assert len(prepared.song.lines) > 0


def test_duration_is_accepted_for_duration_s_as_on_sing_admin() -> None:
    raw = json.loads(_lyrics())
    raw["duration"] = raw.pop("duration_s")
    prepared = prepare_song("x", [("l.json", json.dumps(raw).encode()), ("a.ogg", b"a")])
    assert prepared.song.duration_s == raw["duration"] and prepared.audio_type == "audio/ogg"


@pytest.mark.parametrize(
    "files, says",
    [
        ([("l.json", b"{}")], "Chosen: 1 lyrics, 0 recording"),
        ([("a.mp3", b"a"), ("b.mp3", b"b")], "Chosen: 0 lyrics, 2 recording"),
        ([("l.json", b"{}"), ("photo.jpg", b"x")], "Not a lyrics file or a recording: photo.jpg"),
        ([("l.json", b"{"), ("a.mp3", b"a")], "is not a readable lyrics file"),
        ([("l.json", b"[]"), ("a.mp3", b"a")], "should hold one song"),
        ([("l.json", b'{"language": "hi"}'), ("a.mp3", b"a")], "was not accepted"),
        ([("l.json", b"{}"), ("a.mp3", b"")], "is empty"),
    ],
)
def test_wrong_files_are_refused_before_anything_is_sent(files, says) -> None:
    with pytest.raises(BhajanFileError, match=says):
        prepare_song("x", files)


def test_a_recording_over_the_limit_is_refused() -> None:
    too_big = b"0" * (MAX_SONG_AUDIO_BYTES + 1)
    with pytest.raises(BhajanFileError, match="the limit is 15 MB"):
        prepare_song("x", [("l.json", _lyrics()), ("a.mp3", too_big)])


# --- links in the note -----------------------------------------------------------------------
def test_links_in_a_note_are_picked_out_without_trailing_punctuation() -> None:
    parts = note_parts("Please add: https://youtu.be/abc?t=5. Also http://x.org/a, thanks")
    assert parts == [
        ("Please add: ", False),
        ("https://youtu.be/abc?t=5", True),
        (". Also ", False),
        ("http://x.org/a", True),
        (", thanks", False),
    ]


def test_only_http_links_count() -> None:
    assert note_parts("javascript:alert(1) ftp://x.org www.x.org") == [
        ("javascript:alert(1) ftp://x.org www.x.org", False)
    ]
    assert note_parts("") == []


# --- the gateway source over the chat mock ---------------------------------------------------
@pytest.fixture
def mock():
    mock_karaoke.reset()
    client = TestClient(mock_app.app)
    yield client
    mock_karaoke.reset()


def _gateway(client) -> GatewayBhajanSource:
    return GatewayBhajanSource("http://mock", "token", client=client, headers=ADMIN)


def _suggest(client, title: str, note: str = "") -> str:
    got = client.post("/karaoke/suggestions", json={"title": title, "note": note})
    assert got.status_code == 201
    return got.json()["id"]


def _session(client, title: str, start_in: timedelta) -> str:
    song = client.post("/karaoke/songs", json=json.loads(_lyrics()), headers=ADMIN).json()
    put = client.put(
        f"/karaoke/songs/{song['id']}/audio",
        content=b"a",
        headers={**ADMIN, "Content-Type": "audio/mpeg"},
    )
    assert put.status_code == 200
    start = (datetime.now(UTC) + start_in).isoformat()
    made = client.post(
        "/karaoke/sessions",
        json={"title": title, "start_at": start, "song_ids": [song["id"]]},
        headers=ADMIN,
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


def test_pending_suggestions_and_upcoming_sessions_are_listed(mock) -> None:
    keep = _suggest(mock, "Achyutam Keshavam", "https://example.org")
    gone = _suggest(mock, "Om Jai Jagdish Hare")
    source = _gateway(mock)
    source.decline(gone)
    later = _session(mock, "Thursday", timedelta(days=4))
    sooner = _session(mock, "Sunday", timedelta(days=1))

    assert [s.id for s in source.pending_suggestions()] == [keep]
    assert [s.id for s in source.upcoming_sessions()] == [sooner, later], "soonest first"


def test_add_makes_the_song_puts_it_in_the_session_and_accepts_the_suggestion(mock) -> None:
    suggestion = _suggest(mock, "Achyutam Keshavam")
    session = _session(mock, "Sunday", timedelta(days=1))
    source = _gateway(mock)

    out = source.add_to_session(suggestion, session, _pair("Achyutam Keshavam"))

    assert [s.title for s in out.songs][-1] == "Achyutam Keshavam", "added at the end"
    song_id = out.songs[-1].song_id
    assert mock.get(f"/karaoke/songs/{song_id}/audio").content == b"ID3 audio"
    assert source.pending_suggestions() == []
    decided = mock.get("/karaoke/suggestions", headers=ADMIN).json()["items"][0]
    assert decided["status"] == SuggestionStatus.ACCEPTED.value


def test_a_session_that_has_already_started_says_which_step_failed(mock) -> None:
    suggestion = _suggest(mock, "Achyutam Keshavam")
    session = _session(mock, "Sunday", timedelta(days=1))
    mock.post(f"/karaoke/sessions/{session}/cancel", headers=ADMIN)

    with pytest.raises(SongSavedError, match="^Step 3 of 4"):
        _gateway(mock).add_to_session(suggestion, session, _pair())
    assert [s.id for s in _gateway(mock).pending_suggestions()] == [suggestion], "still pending"


@pytest.mark.parametrize(
    "status, body, says",
    [
        (401, {}, "did not accept this console's token"),
        (403, {}, "not a moderator or admin"),
        (409, {"detail": "Already decided"}, "Declining: Already decided"),
        (502, "bad gateway", "Declining: error 502"),
    ],
)
def test_gateway_refusals_are_said_plainly(status, body, says) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if isinstance(body, dict):
            return httpx.Response(status, json=body)
        return httpx.Response(status, text=body)

    client = httpx.Client(transport=httpx.MockTransport(answer), base_url="http://gw")
    with pytest.raises(SourceError, match=says):
        GatewayBhajanSource("http://gw", "secret-token", client=client).decline("s1")


def test_an_unreachable_gateway_is_said_plainly() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = httpx.Client(transport=httpx.MockTransport(fail), base_url="http://gw")
    with pytest.raises(SourceError, match="could not reach the gateway"):
        GatewayBhajanSource("http://gw", "t", client=client).pending_suggestions()


# --- the sample source and the environment ----------------------------------------------------
def test_the_sample_source_adds_and_declines() -> None:
    source = FixtureBhajanSource()
    first, second = source.pending_suggestions()
    session = source.upcoming_sessions()[0]

    source.add_to_session(first.id, session.id, _pair("Achyutam Keshavam"))
    source.decline(second.id)

    assert source.pending_suggestions() == []
    assert source.added == [("Achyutam Keshavam", session.id)]
    with pytest.raises(SourceError, match="already decided"):
        source.decline(second.id)


def test_the_environment_picks_the_source_like_the_queue() -> None:
    assert isinstance(build_bhajan_source_from_env({}), FixtureBhajanSource)
    chosen = build_bhajan_source_from_env(
        {
            "CONSOLE_SOURCE": "gateway",
            "CONSOLE_GATEWAY_URL": "https://gw.example/",
            "CONSOLE_GATEWAY_TOKEN": "secret-token",
        }
    )
    assert isinstance(chosen, GatewayBhajanSource)
    assert chosen.label.endswith("https://gw.example") and "secret-token" not in chosen.label

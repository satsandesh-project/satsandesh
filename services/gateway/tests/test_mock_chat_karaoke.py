"""Bhajan karaoke in the mock chat gateway: what the elder app builds against. Same rules as the real
routes will have: only an admin adds songs, schedules, starts early, cancels and decides
suggestions; anyone reads sessions and songs and suggests; a session's status follows the clock;
a song without its recording cannot be scheduled."""

from datetime import UTC, datetime, timedelta

import pytest
from contracts.chat.karaoke import (
    SONG_GAP_SECONDS,
    KaraokeSessionList,
    KaraokeSessionOut,
    SessionStatus,
    SongOut,
    SuggestionList,
    SuggestionOut,
)
from contracts.chat.mock import app as mock_app
from contracts.chat.mock import karaoke as mock_karaoke
from fastapi.testclient import TestClient

ADMIN = {"X-Mock-User-Id": "admin-1", "X-Mock-Role": "admin"}
ANAND = {"X-Mock-User-Id": "anand"}
BHAVYA = {"X-Mock-User-Id": "bhavya"}
MP3 = {"Content-Type": "audio/mpeg"}


@pytest.fixture
def client():
    with TestClient(mock_app.app) as test_client:
        yield test_client
    mock_karaoke.reset()


def _song_body(duration=60.0) -> dict:
    return {
        "title": "Radhe Govinda",
        "language": "hi",
        "duration_s": duration,
        "lines": [
            {"t": 1.0, "end": 4.0, "phase": "lead", "text": "राधे गोविंदा"},
            {"t": 4.3, "end": 7.0, "phase": "you", "text": "राधे गोविंदा"},
        ],
    }


def _song(client, *, audio=True, duration=60.0) -> str:
    made = client.post("/karaoke/songs", json=_song_body(duration), headers=ADMIN)
    assert made.status_code == 201, made.text
    song_id = made.json()["id"]
    if audio:
        up = client.put(
            f"/karaoke/songs/{song_id}/audio", content=b"ID3fake", headers={**ADMIN, **MP3}
        )
        assert up.status_code == 200, up.text
    return song_id


def _session(client, song_ids, *, start_in=timedelta(hours=1)) -> dict:
    start = (datetime.now(UTC) + start_in).isoformat()
    made = client.post(
        "/karaoke/sessions",
        json={"title": "Evening", "start_at": start, "song_ids": song_ids},
        headers=ADMIN,
    )
    assert made.status_code == 201, made.text
    return made.json()


# --- songs -------------------------------------------------------------------------------------


def test_only_an_admin_adds_a_song_or_its_audio(client) -> None:
    assert client.post("/karaoke/songs", json=_song_body(), headers=ANAND).status_code == 403
    song_id = _song(client, audio=False)
    put = client.put(f"/karaoke/songs/{song_id}/audio", content=b"x", headers={**ANAND, **MP3})
    assert put.status_code == 403


def test_anyone_reads_a_song_and_its_recording(client) -> None:
    song_id = _song(client)
    song = SongOut.model_validate(client.get(f"/karaoke/songs/{song_id}", headers=ANAND).json())
    assert song.has_audio and song.lines[1].phase.value == "you"
    audio = client.get(song.audio_url, headers=ANAND)
    assert audio.status_code == 200 and audio.content == b"ID3fake"
    assert audio.headers["content-type"].startswith("audio/mpeg")


def test_audio_must_be_a_known_type_and_not_empty(client) -> None:
    song_id = _song(client, audio=False)
    bad = client.put(
        f"/karaoke/songs/{song_id}/audio",
        content=b"x",
        headers={**ADMIN, "Content-Type": "text/plain"},
    )
    assert bad.status_code == 415
    empty = client.put(f"/karaoke/songs/{song_id}/audio", content=b"", headers={**ADMIN, **MP3})
    assert empty.status_code == 400


def test_the_song_list_is_for_admins(client) -> None:
    _song(client)
    assert client.get("/karaoke/songs", headers=ANAND).status_code == 403
    assert len(client.get("/karaoke/songs", headers=ADMIN).json()["items"]) == 1


def _update_body(duration=90.0, title="Radhe Govinda Gopala") -> dict:
    return {
        "title": title,
        "duration_s": duration,
        "lines": [
            {"t": 2.0, "end": 5.0, "phase": "lead", "text": "राधे गोपाला"},
            {"t": 5.0, "end": 8.0, "phase": "you", "text": "राधे गोपाला"},
        ],
    }


def test_an_admin_changes_a_songs_lyrics_and_sessions_see_it(client) -> None:
    song_id = _song(client)
    upcoming = _session(client, [song_id, _song(client)])
    assert (
        client.put(f"/karaoke/songs/{song_id}", json=_update_body(), headers=ANAND).status_code
        == 403
    )
    changed = client.put(f"/karaoke/songs/{song_id}", json=_update_body(), headers=ADMIN)
    assert changed.status_code == 200, changed.text
    song = SongOut.model_validate(client.get(f"/karaoke/songs/{song_id}", headers=ANAND).json())
    assert song.title == "Radhe Govinda Gopala" and song.lines[0].text == "राधे गोपाला"
    assert song.language == "hi" and song.has_audio
    session = client.get(f"/karaoke/sessions/{upcoming['id']}", headers=ANAND).json()
    assert session["songs"][0]["duration_s"] == 90.0
    assert session["songs"][1]["offset_s"] == 90.0 + SONG_GAP_SECONDS


def test_a_song_cannot_change_while_it_is_live_or_if_unknown(client) -> None:
    song_id = _song(client)
    _session(client, [song_id], start_in=timedelta(seconds=-5))
    live = client.put(f"/karaoke/songs/{song_id}", json=_update_body(), headers=ADMIN)
    assert live.status_code == 409
    assert client.put("/karaoke/songs/nope", json=_update_body(), headers=ADMIN).status_code == 404


def test_a_longer_song_cannot_bring_an_ended_session_back(client) -> None:
    song_id = _song(client)
    _session(client, [song_id], start_in=timedelta(minutes=-5))
    path = f"/karaoke/songs/{song_id}"
    assert client.put(path, json=_update_body(600), headers=ADMIN).status_code == 409
    assert client.put(path, json=_update_body(200), headers=ADMIN).status_code == 200


# --- sessions ----------------------------------------------------------------------------------


def test_only_an_admin_schedules_and_a_song_needs_its_recording(client) -> None:
    ready, bare = _song(client), _song(client, audio=False)
    start = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    body = {"title": "Evening", "start_at": start, "song_ids": [ready]}
    assert client.post("/karaoke/sessions", json=body, headers=ANAND).status_code == 403
    assert (
        client.post(
            "/karaoke/sessions", json={**body, "song_ids": [ready, bare]}, headers=ADMIN
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/karaoke/sessions", json={**body, "song_ids": ["nope"]}, headers=ADMIN
        ).status_code
        == 404
    )


def test_the_songs_play_back_to_back_in_the_order_given(client) -> None:
    a, b = _song(client, duration=100), _song(client, duration=40)
    session = KaraokeSessionOut.model_validate(_session(client, [a, b]))
    assert [s.song_id for s in session.songs] == [a, b]
    assert session.songs[1].offset_s == 100.0 + SONG_GAP_SECONDS
    assert session.total_duration_s == 140.0 + SONG_GAP_SECONDS
    assert session.status is SessionStatus.SCHEDULED


def test_the_status_follows_the_clock(client) -> None:
    song_id = _song(client, duration=60)
    live = _session(client, [song_id], start_in=timedelta(seconds=-10))
    ended = _session(client, [song_id], start_in=timedelta(minutes=-5))
    assert client.get(f"/karaoke/sessions/{live['id']}").json()["status"] == "live"
    assert client.get(f"/karaoke/sessions/{ended['id']}").json()["status"] == "ended"


def test_anyone_sees_the_list_live_first(client) -> None:
    song_id = _song(client)
    later = _session(client, [song_id], start_in=timedelta(hours=2))
    live = _session(client, [song_id], start_in=timedelta(seconds=-5))
    listed = KaraokeSessionList.model_validate(
        client.get("/karaoke/sessions", headers=ANAND).json()
    )
    assert [s.id for s in listed.items] == [live["id"], later["id"]]


def test_start_now_begins_in_a_few_seconds_and_only_once(client) -> None:
    song_id = _song(client)
    session = _session(client, [song_id])
    assert (
        client.post(f"/karaoke/sessions/{session['id']}/start-now", headers=ANAND).status_code
        == 403
    )
    started = client.post(f"/karaoke/sessions/{session['id']}/start-now", headers=ADMIN).json()
    assert started["started_early"] is True
    start_at = datetime.fromisoformat(started["start_at"])
    assert timedelta(0) < start_at - datetime.now(UTC) <= timedelta(seconds=6)


def test_a_cancelled_session_stays_cancelled(client) -> None:
    song_id = _song(client)
    session = _session(client, [song_id])
    assert (
        client.post(f"/karaoke/sessions/{session['id']}/cancel", headers=ANAND).status_code == 403
    )
    assert (
        client.post(f"/karaoke/sessions/{session['id']}/cancel", headers=ADMIN).json()["status"]
        == "cancelled"
    )
    assert (
        client.post(f"/karaoke/sessions/{session['id']}/start-now", headers=ADMIN).status_code
        == 409
    )
    assert (
        client.post(f"/karaoke/sessions/{session['id']}/cancel", headers=ADMIN).status_code == 409
    )


def test_the_clock_is_open_to_all(client) -> None:
    now = datetime.fromisoformat(client.get("/karaoke/time").json()["now"])
    assert abs(now - datetime.now(UTC)) < timedelta(seconds=5)


# --- suggestions -------------------------------------------------------------------------------


def test_anyone_suggests_and_sees_only_their_own(client) -> None:
    mine = SuggestionOut.model_validate(
        client.post(
            "/karaoke/suggestions", json={"title": "Achyutam Keshavam"}, headers=ANAND
        ).json()
    )
    client.post("/karaoke/suggestions", json={"title": "Om Jai Jagdish"}, headers=BHAVYA)
    assert mine.status.value == "pending"
    seen = SuggestionList.model_validate(client.get("/karaoke/suggestions", headers=ANAND).json())
    assert [s.title for s in seen.items] == ["Achyutam Keshavam"]
    assert len(client.get("/karaoke/suggestions", headers=ADMIN).json()["items"]) == 2


def test_only_an_admin_decides_and_only_once(client) -> None:
    made = client.post(
        "/karaoke/suggestions", json={"title": "Achyutam Keshavam"}, headers=ANAND
    ).json()
    path = f"/karaoke/suggestions/{made['id']}/decide"
    assert client.post(path, json={"status": "accepted"}, headers=ANAND).status_code == 403
    assert (
        client.post(path, json={"status": "accepted"}, headers=ADMIN).json()["status"] == "accepted"
    )
    assert client.post(path, json={"status": "declined"}, headers=ADMIN).status_code == 409


def test_a_song_is_added_to_the_end_of_a_session_that_has_not_started(client) -> None:
    first, second = _song(client), _song(client, duration=30.0)
    session = _session(client, [first])
    path = f"/karaoke/sessions/{session['id']}/songs"
    assert client.post(path, json={"song_id": second}, headers=ANAND).status_code == 403
    added = client.post(path, json={"song_id": second}, headers=ADMIN)
    assert added.status_code == 200, added.text
    songs = added.json()["songs"]
    assert [s["song_id"] for s in songs] == [first, second]
    assert songs[1]["offset_s"] == songs[0]["duration_s"] + SONG_GAP_SECONDS


def test_adding_a_song_is_refused_once_live_without_a_recording_or_unknown(client) -> None:
    ready, bare = _song(client), _song(client, audio=False)
    upcoming = _session(client, [ready])
    path = f"/karaoke/sessions/{upcoming['id']}/songs"
    assert client.post(path, json={"song_id": bare}, headers=ADMIN).status_code == 409
    assert client.post(path, json={"song_id": "nope"}, headers=ADMIN).status_code == 404
    missing = client.post("/karaoke/sessions/nope/songs", json={"song_id": ready}, headers=ADMIN)
    assert missing.status_code == 404
    live = _session(client, [ready], start_in=timedelta(seconds=-5))
    on_air = client.post(
        f"/karaoke/sessions/{live['id']}/songs", json={"song_id": ready}, headers=ADMIN
    )
    assert on_air.status_code == 409

"""Bhajan karaoke routes (`/karaoke/*`, app/karaoke.py) on a real Postgres.

The rules that matter: only an admin or moderator with a signed token adds songs and recordings,
schedules, starts early, cancels and decides; a bare-UUID (legacy) token is not enough for those;
anyone signed in reads sessions, songs and recordings and suggests; a recording lives in the
database; a session's status follows the clock; a song without its recording cannot be scheduled.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from contracts.chat.karaoke import (
    SONG_GAP_SECONDS,
    KaraokeSessionList,
    KaraokeSessionOut,
    SessionStatus,
    SongOut,
    SuggestionList,
)

from app.db.karaoke import KaraokeSong
from app.db.models import User as DbUser
from app.tokens import issue_token

MP3 = {"Content-Type": "audio/mpeg"}
AUDIO = b"ID3\x03fake-mp3-bytes"


def _user(db_session, name, role="elder"):
    user = DbUser(name=name, preferred_language="hi", role=role)
    db_session.add(user)
    db_session.commit()
    return user


def _as(user):
    return {"Authorization": f"Bearer {issue_token(user.id)}"}


def _legacy(user):
    return {"Authorization": f"Bearer {user.id}"}


@pytest.fixture
def admin(db_session):
    return _user(db_session, "Asha", "admin")


@pytest.fixture
def moderator(db_session):
    return _user(db_session, "Mohan", "moderator")


@pytest.fixture
def elder(db_session):
    return _user(db_session, "Anand")


def _song_body(duration=60.0, title="राधे गोविंदा"):
    return {
        "title": title,
        "language": "hi",
        "duration_s": duration,
        "lines": [
            {"t": 1.0, "end": 4.0, "phase": "lead", "text": "राधे गोविंदा"},
            {"t": 4.3, "end": 7.0, "phase": "you", "text": "राधे गोविंदा",
             "words": [{"t": 4.3, "e": 5.5}, {"t": 5.5, "e": 7.0}]},
        ],
    }  # fmt: skip


def _song(client, who, *, audio=True, duration=60.0) -> str:
    made = client.post("/karaoke/songs", json=_song_body(duration), headers=_as(who))
    assert made.status_code == 201, made.text
    song_id = made.json()["id"]
    if audio:
        up = client.put(
            f"/karaoke/songs/{song_id}/audio", content=AUDIO, headers={**_as(who), **MP3}
        )
        assert up.status_code == 200, up.text
    return song_id


def _schedule(client, who, song_ids, *, start_in=timedelta(hours=1)):
    start = (datetime.now(UTC) + start_in).isoformat()
    body = {"title": "Sunday bhajans", "start_at": start, "song_ids": song_ids}
    return client.post("/karaoke/sessions", json=body, headers=_as(who))


# --- songs -------------------------------------------------------------------------------------


def test_an_admin_adds_a_song_and_its_recording_lives_in_the_database(
    client, admin, elder, db_session
) -> None:
    song_id = _song(client, admin)
    stored = db_session.get(KaraokeSong, __import__("uuid").UUID(song_id))
    db_session.refresh(stored)
    assert stored.audio == AUDIO and stored.audio_type == "audio/mpeg"
    song = SongOut.model_validate(
        client.get(f"/karaoke/songs/{song_id}", headers=_legacy(elder)).json()
    )
    assert song.has_audio and song.lines[1].words[1].t == 5.5
    audio = client.get(song.audio_url, headers=_legacy(elder))
    assert audio.status_code == 200 and audio.content == AUDIO
    assert audio.headers["content-type"].startswith("audio/mpeg")


def test_a_new_recording_gets_a_new_address_so_no_stale_copy_is_played(
    client, admin, elder
) -> None:
    """The recording is cached for a day, so its URL carries a version (its size)."""
    song_id = _song(client, admin)
    first = client.get(f"/karaoke/songs/{song_id}", headers=_legacy(elder)).json()["audio_url"]
    assert first.endswith(f"?v={len(AUDIO)}")
    again = client.put(
        f"/karaoke/songs/{song_id}/audio",
        content=AUDIO + b"more",
        headers={**_as(admin), "Content-Type": "audio/mpeg"},
    )
    assert again.status_code == 200, again.text
    second = client.get(f"/karaoke/songs/{song_id}", headers=_legacy(elder)).json()["audio_url"]
    assert second != first and second.endswith(f"?v={len(AUDIO) + 4}")
    assert client.get(second, headers=_legacy(elder)).content == AUDIO + b"more"


@pytest.mark.parametrize("who", ["elder", "legacy_admin"])
def test_adding_songs_needs_an_admin_with_a_signed_token(client, admin, elder, who) -> None:
    headers = _as(elder) if who == "elder" else _legacy(admin)
    assert client.post("/karaoke/songs", json=_song_body(), headers=headers).status_code in (
        401,
        403,
    )
    song_id = _song(client, admin, audio=False)
    put = client.put(f"/karaoke/songs/{song_id}/audio", content=AUDIO, headers={**headers, **MP3})
    assert put.status_code in (401, 403)


def test_a_moderator_may_add_songs_too(client, moderator) -> None:
    _song(client, moderator)


def test_a_recording_must_be_a_known_type_and_not_empty(client, admin) -> None:
    song_id = _song(client, admin, audio=False)
    path = f"/karaoke/songs/{song_id}/audio"
    bad = client.put(path, content=AUDIO, headers={**_as(admin), "Content-Type": "text/plain"})
    assert bad.status_code == 415
    assert client.put(path, content=b"", headers={**_as(admin), **MP3}).status_code == 400


def test_bad_lyrics_are_refused_before_anything_is_stored(client, admin, db_session) -> None:
    body = _song_body()
    body["lines"][1]["words"] = [{"t": 4.3, "e": 5.5}]  # one time for two words
    assert client.post("/karaoke/songs", json=body, headers=_as(admin)).status_code == 422
    assert db_session.query(KaraokeSong).count() == 0


def test_a_missing_song_or_recording_is_404(client, admin, elder) -> None:
    song_id = _song(client, admin, audio=False)
    assert client.get(f"/karaoke/songs/{song_id}/audio", headers=_legacy(elder)).status_code == 404
    assert client.get("/karaoke/songs/not-a-uuid", headers=_legacy(elder)).status_code == 404


def test_the_song_list_is_for_admins_and_never_loads_recordings(client, admin, elder) -> None:
    _song(client, admin)
    assert client.get("/karaoke/songs", headers=_as(elder)).status_code == 403
    items = client.get("/karaoke/songs", headers=_as(admin)).json()["items"]
    assert len(items) == 1 and items[0]["has_audio"] is True and "audio" not in items[0]


def _update_body(duration=90.0):
    return {
        "title": "राधे गोपाला",
        "duration_s": duration,
        "lines": [
            {"t": 2.0, "end": 5.0, "phase": "lead", "text": "राधे गोपाला"},
            {"t": 5.0, "end": 8.0, "phase": "you", "text": "राधे गोपाला"},
        ],
    }


def test_an_admin_changes_a_songs_lyrics_and_sessions_see_it(
    client, admin, moderator, elder
) -> None:
    song_id, other = _song(client, admin), _song(client, admin)
    upcoming = _schedule(client, admin, [song_id, other]).json()
    path = f"/karaoke/songs/{song_id}"
    for headers in (_as(elder), _legacy(admin)):
        assert client.put(path, json=_update_body(), headers=headers).status_code in (401, 403)
    changed = client.put(path, json=_update_body(), headers=_as(moderator))
    assert changed.status_code == 200, changed.text
    song = SongOut.model_validate(client.get(path, headers=_legacy(elder)).json())
    assert song.title == "राधे गोपाला" and song.lines[0].t == 2.0 and song.lines[1].words is None
    assert song.language == "hi" and song.has_audio and song.duration_s == 90.0
    session = client.get(f"/karaoke/sessions/{upcoming['id']}", headers=_legacy(elder)).json()
    assert session["songs"][0]["title"] == "राधे गोपाला"
    assert session["songs"][1]["offset_s"] == 90.0 + SONG_GAP_SECONDS


def test_a_song_cannot_change_while_live_unknown_or_with_bad_lyrics(client, admin) -> None:
    song_id = _song(client, admin)
    path = f"/karaoke/songs/{song_id}"
    bad = _update_body(duration=3.0)  # a line starts after the end
    assert client.put(path, json=bad, headers=_as(admin)).status_code == 422
    unknown = client.put(f"/karaoke/songs/{uuid.uuid4()}", json=_update_body(), headers=_as(admin))
    assert unknown.status_code == 404
    # An ended or cancelled session does not hold the song back; a live one does.
    _schedule(client, admin, [song_id], start_in=timedelta(minutes=-5))
    assert client.put(path, json=_update_body(), headers=_as(admin)).status_code == 200
    _schedule(client, admin, [song_id], start_in=timedelta(seconds=-5))
    assert client.put(path, json=_update_body(), headers=_as(admin)).status_code == 409


def test_a_longer_song_cannot_bring_an_ended_session_back(client, admin) -> None:
    song_id = _song(client, admin, duration=60)
    path = f"/karaoke/songs/{song_id}"
    ended = _schedule(client, admin, [song_id], start_in=timedelta(minutes=-5)).json()
    session = f"/karaoke/sessions/{ended['id']}"
    refused = client.put(path, json=_update_body(duration=600), headers=_as(admin))
    assert refused.status_code == 409, refused.text
    assert client.get(session, headers=_as(admin)).json()["status"] == "ended"
    assert client.get(path, headers=_as(admin)).json()["duration_s"] == 60
    # Longer, but still over before now: allowed.
    assert client.put(path, json=_update_body(duration=200), headers=_as(admin)).status_code == 200
    assert client.get(session, headers=_as(admin)).json()["status"] == "ended"


# --- sessions ----------------------------------------------------------------------------------


def test_only_an_admin_schedules_and_every_song_needs_its_recording(client, admin, elder) -> None:
    ready, bare = _song(client, admin), _song(client, admin, audio=False)
    assert _schedule(client, elder, [ready]).status_code == 403
    assert _schedule(client, admin, [ready, bare]).status_code == 409
    assert _schedule(client, admin, ["00000000-0000-0000-0000-000000000000"]).status_code == 404


def test_songs_play_back_to_back_in_the_order_given(client, admin, elder) -> None:
    long, short = _song(client, admin, duration=100), _song(client, admin, duration=40)
    made = _schedule(client, admin, [short, long])
    assert made.status_code == 201, made.text
    session = KaraokeSessionOut.model_validate(made.json())
    assert [s.song_id for s in session.songs] == [short, long]
    assert [s.offset_s for s in session.songs] == [0.0, 40.0 + SONG_GAP_SECONDS]
    assert session.total_duration_s == 140.0 + SONG_GAP_SECONDS
    assert session.status is SessionStatus.SCHEDULED


def test_the_status_follows_the_clock(client, admin, elder) -> None:
    song_id = _song(client, admin, duration=60)
    live = _schedule(client, admin, [song_id], start_in=timedelta(seconds=-10)).json()
    ended = _schedule(client, admin, [song_id], start_in=timedelta(minutes=-5)).json()
    assert (
        client.get(f"/karaoke/sessions/{live['id']}", headers=_legacy(elder)).json()["status"]
        == "live"
    )
    assert (
        client.get(f"/karaoke/sessions/{ended['id']}", headers=_legacy(elder)).json()["status"]
        == "ended"
    )


def test_anyone_signed_in_sees_the_list_live_first(client, admin, elder) -> None:
    song_id = _song(client, admin)
    later = _schedule(client, admin, [song_id], start_in=timedelta(hours=2)).json()
    live = _schedule(client, admin, [song_id], start_in=timedelta(seconds=-5)).json()
    listed = KaraokeSessionList.model_validate(
        client.get("/karaoke/sessions", headers=_legacy(elder)).json()
    )
    assert [s.id for s in listed.items] == [live["id"], later["id"]]
    assert client.get("/karaoke/sessions").status_code == 401


def test_start_now_begins_a_few_seconds_later_and_only_from_scheduled(client, admin, elder) -> None:
    song_id = _song(client, admin)
    session = _schedule(client, admin, [song_id]).json()
    path = f"/karaoke/sessions/{session['id']}/start-now"
    assert client.post(path, headers=_as(elder)).status_code == 403
    started = client.post(path, headers=_as(admin)).json()
    assert started["started_early"] is True
    lead = datetime.fromisoformat(started["start_at"]) - datetime.now(UTC)
    assert timedelta(0) < lead <= timedelta(seconds=6)


def test_a_cancelled_session_stays_cancelled(client, admin) -> None:
    song_id = _song(client, admin)
    session = _schedule(client, admin, [song_id]).json()
    cancel = f"/karaoke/sessions/{session['id']}/cancel"
    assert client.post(cancel, headers=_as(admin)).json()["status"] == "cancelled"
    assert client.post(cancel, headers=_as(admin)).status_code == 409
    assert (
        client.post(f"/karaoke/sessions/{session['id']}/start-now", headers=_as(admin)).status_code
        == 409
    )


def test_the_clock_is_open_and_close_to_now(client) -> None:
    now = datetime.fromisoformat(client.get("/karaoke/time").json()["now"])
    assert abs(now - datetime.now(UTC)) < timedelta(seconds=5)


# --- suggestions -------------------------------------------------------------------------------


def test_anyone_suggests_and_sees_only_their_own(client, admin, elder, db_session) -> None:
    other = _user(db_session, "Bhavya")
    made = client.post(
        "/karaoke/suggestions",
        json={"title": "Achyutam Keshavam", "note": "slow"},
        headers=_legacy(elder),
    )
    assert made.status_code == 201 and made.json()["suggested_by_name"] == "Anand"
    client.post("/karaoke/suggestions", json={"title": "Om Jai Jagdish"}, headers=_legacy(other))
    mine = SuggestionList.model_validate(
        client.get("/karaoke/suggestions", headers=_legacy(elder)).json()
    )
    assert [s.title for s in mine.items] == ["Achyutam Keshavam"]
    assert len(client.get("/karaoke/suggestions", headers=_as(admin)).json()["items"]) == 2
    # An admin with only a bare UUID is treated like anyone else: their own only.
    assert client.get("/karaoke/suggestions", headers=_legacy(admin)).json()["items"] == []


def test_only_an_admin_decides_and_only_once(client, admin, elder) -> None:
    made = client.post(
        "/karaoke/suggestions", json={"title": "Achyutam Keshavam"}, headers=_legacy(elder)
    ).json()
    path = f"/karaoke/suggestions/{made['id']}/decide"
    assert client.post(path, json={"status": "accepted"}, headers=_as(elder)).status_code == 403
    assert client.post(path, json={"status": "pending"}, headers=_as(admin)).status_code == 422
    assert (
        client.post(path, json={"status": "accepted"}, headers=_as(admin)).json()["status"]
        == "accepted"
    )
    assert client.post(path, json={"status": "declined"}, headers=_as(admin)).status_code == 409


def test_a_song_is_added_to_the_end_of_a_scheduled_session(client, admin, elder) -> None:
    first, second = _song(client, admin), _song(client, admin, duration=30.0)
    session = _schedule(client, admin, [first]).json()
    path = f"/karaoke/sessions/{session['id']}/songs"
    assert client.post(path, json={"song_id": second}, headers=_as(elder)).status_code == 403
    added = client.post(path, json={"song_id": second}, headers=_as(admin))
    assert added.status_code == 200, added.text
    songs = added.json()["songs"]
    assert [s["song_id"] for s in songs] == [first, second]
    assert songs[1]["offset_s"] == 60.0 + SONG_GAP_SECONDS
    again = client.get(f"/karaoke/sessions/{session['id']}", headers=_legacy(elder)).json()
    assert [s["song_id"] for s in again["songs"]] == [first, second]


def test_adding_a_song_is_refused_once_live_without_a_recording_or_unknown(client, admin) -> None:
    ready, bare = _song(client, admin), _song(client, admin, audio=False)
    upcoming = _schedule(client, admin, [ready]).json()
    path = f"/karaoke/sessions/{upcoming['id']}/songs"
    assert client.post(path, json={"song_id": bare}, headers=_as(admin)).status_code == 409
    unknown = client.post(path, json={"song_id": str(uuid.uuid4())}, headers=_as(admin))
    assert unknown.status_code == 404
    live = _schedule(client, admin, [ready], start_in=timedelta(seconds=-5)).json()
    on_air = client.post(
        f"/karaoke/sessions/{live['id']}/songs", json={"song_id": ready}, headers=_as(admin)
    )
    assert on_air.status_code == 409

"""The satsang broadcast in the mock chat gateway: what the elder app builds against.

Same rules as the real routes will have -- only a moderator schedules, cancels and rotates;
exactly one satsang is live at a time; the key is what authorises going on air and is returned
exactly once; and an elder is never told the key, the speaker's internal id, or our bookkeeping.

`test_the_key_never_appears_in_any_other_response` is the one to read: it takes the real key out
of the create response and then asserts that string appears in **no** other response body. That
is the check OPEN_QUESTIONS #25 was missing -- not "the admin path works", but "the thing we must
not hand out is not in anything we hand out".
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from contracts.chat.admin_org import AdminActionsOut
from contracts.chat.mock import admin_org as mock_admin
from contracts.chat.mock import app as mock_app
from contracts.chat.mock import satsang as mock_satsang
from contracts.chat.satsang import (
    SatsangSessionAdminList,
    SatsangSessionCreated,
    SatsangSessionList,
    SatsangSessionOut,
    SatsangSessionPublic,
    SatsangStatus,
)
from fastapi.testclient import TestClient

MOD = {"X-Mock-User-Id": "moderator-1", "X-Mock-Role": "moderator"}
ADMIN = {"X-Mock-User-Id": "admin-1", "X-Mock-Role": "admin"}
ELDER = {"X-Mock-User-Id": "anand"}


@pytest.fixture
def client():
    with TestClient(mock_app.app) as test_client:
        yield test_client
    mock_satsang.reset()
    mock_admin._actions.clear()


def _in(minutes: int) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


def _schedule(client, *, minutes: int = 10, headers=MOD, title="Thursday discourse"):
    resp = client.post(
        "/sessions",
        json={
            "title": title,
            "speaker_user_id": "user-swami-1",
            "scheduled_start_at": _in(minutes),
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return SatsangSessionCreated.model_validate(resp.json())


def _publish(client, made, key=None):
    """What nginx-rtmp sends (prototype-verified on Debian's libnginx-mod-rtmp 1.2.2): the stream
    NAME, which is the session id, and the key as a separate argument of the publish URL."""
    return client.post(
        "/sessions/ingest/publish",
        json={"name": made.session.id, "key": made.stream_key if key is None else key},
    )


def _done(client, made):
    return client.post(
        "/sessions/ingest/done", json={"name": made.session.id, "key": made.stream_key}
    )


# --- who may schedule ---------------------------------------------------------------------------


@pytest.mark.parametrize("headers", [ELDER, {"X-Mock-User-Id": "stranger", "X-Mock-Role": "elder"}])
def test_only_a_moderator_or_admin_schedules_a_satsang(client, headers) -> None:
    resp = client.post(
        "/sessions",
        json={"title": "t", "speaker_user_id": "u", "scheduled_start_at": _in(30)},
        headers=headers,
    )
    assert resp.status_code == 403
    assert mock_satsang._sessions == {}


def test_a_new_satsang_is_scheduled_has_not_started_and_returns_its_key_once(client) -> None:
    made = _schedule(client, headers=ADMIN)
    assert made.session.status is SatsangStatus.SCHEDULED
    assert made.session.started_at is None and made.session.ended_at is None
    assert made.session.reminder_sent_at is None
    assert made.stream_key and made.stream_key in made.ingest_url
    assert made.ingest_url.startswith("rtmp://")


def test_the_ingest_url_names_the_session_and_carries_the_key_only_as_an_argument(client) -> None:
    """nginx-rtmp names the HLS playlist and segments after the stream NAME. If the name were the
    key, every listener's URL would carry the speaker's secret -- seen on a real nginx-rtmp. So the
    stream is named by the session id and the key travels as `?key=`."""
    made = _schedule(client, minutes=5)
    assert made.ingest_url == f"rtmp://localhost:1935/live/{made.session.id}?key={made.stream_key}"
    _publish(client, made)
    item = client.get("/sessions", headers=ELDER).json()["items"][0]
    assert item["hls_url"] == f"/hls/{made.session.id}.m3u8"
    assert made.stream_key not in item["hls_url"]


def test_a_valid_key_under_another_sessions_name_is_refused(client) -> None:
    mine = _schedule(client, title="mine", minutes=5)
    other = _schedule(client, title="other", minutes=5)
    assert _publish(client, other, key=mine.stream_key).status_code == 403
    assert all(r["status"] is SatsangStatus.SCHEDULED for r in mock_satsang._sessions.values())


def test_a_start_time_without_a_timezone_is_refused_by_the_route(client) -> None:
    resp = client.post(
        "/sessions",
        json={"title": "t", "speaker_user_id": "u", "scheduled_start_at": "2026-10-15T19:00:00"},
        headers=MOD,
    )
    assert resp.status_code == 422


# --- the key is a credential --------------------------------------------------------------------


def test_the_key_never_appears_in_any_other_response(client) -> None:
    """The check #25 was missing: not "the admin path works" but "the secret is in nothing else"."""
    made = _schedule(client)
    key = made.stream_key
    session_id = made.session.id

    reads = {
        "elder listing": client.get("/sessions", headers=ELDER),
        "console listing": client.get("/sessions/manage", headers=MOD),
        "one satsang, scheduled": client.get(f"/sessions/{session_id}", headers=ELDER),
        "cancel": client.post(f"/sessions/{session_id}/cancel", headers=MOD),
        "one satsang, cancelled": client.get(f"/sessions/{session_id}", headers=ELDER),
    }
    for label, resp in reads.items():
        assert resp.status_code == 200, (label, resp.text)
        assert key not in json.dumps(resp.json()), f"the stream key leaked through {label}"
        assert "stream_key" not in json.dumps(resp.json()), label


def test_an_elder_listing_carries_no_key_no_speaker_id_and_no_bookkeeping(client) -> None:
    _schedule(client)
    listing = SatsangSessionList.model_validate(client.get("/sessions", headers=ELDER).json())
    assert len(listing.items) == 1
    raw = json.dumps(listing.model_dump(mode="json"))
    for leaked in ("stream_key", "speaker_user_id", "reminder_sent_at", "created_by", "ingest_url"):
        assert leaked not in raw, leaked
    assert listing.items[0].speaker_name


def test_no_get_route_under_sessions_reads_a_key_back(client) -> None:
    """By design: the real gateway stores only the SHA-256 and could not answer such a route.

    Enumerated from the OpenAPI schema, so a GET added later is covered without anyone
    remembering to come back here. **Not** from `app.routes`: in FastAPI 0.143 `include_router`
    appends one opaque `_IncludedRouter` object rather than flattening the child routes, so every
    router-mounted path is invisible there -- an earlier version of this test looked there, found
    nothing, and would have passed while checking nothing. Hence the guard below."""
    made = _schedule(client)
    # A question needs a live satsang and a spoken one has an audio route, so the routes under
    # `/sessions/{id}/questions*` are walked with a real question in them, not skipped.
    assert _publish(client, made).status_code == 200
    asked = client.post(
        f"/sessions/{made.session.id}/questions",
        json={"media_ref": {"uri": "media:abc", "format": "webm_opus"}},
        headers=ELDER,
    )
    assert asked.status_code == 201, asked.text
    # The same for the speaker's cards: a card that has been shown, so its audio route answers too.
    card = client.post(
        f"/sessions/{made.session.id}/captions",
        json={"text": "Truth alone triumphs."},
        headers={"X-Mock-User-Id": "user-swami-1"},
    )
    assert card.status_code == 201, card.text
    shown = client.post(
        f"/sessions/{made.session.id}/captions/{card.json()['id']}/show",
        headers={"X-Mock-User-Id": "user-swami-1"},
    )
    assert shown.status_code == 200, shown.text
    schema = mock_app.app.openapi()["paths"]
    gets = sorted(p for p, ops in schema.items() if p.startswith("/sessions") and "get" in ops)
    assert gets, "no GET found under /sessions: this test would be checking nothing"
    assert "/sessions/{session_id}" in gets, "the single-satsang read is not being checked"
    assert "/sessions/{session_id}/questions/{question_id}/audio" in gets, "questions not walked"
    assert "/sessions/{session_id}/captions" in gets, "the speaker's cards are not being walked"
    assert "/sessions/{session_id}/captions/{card_id}/audio/{lang}" in gets, "card audio not walked"
    for path in gets:
        url = (
            path.replace("{session_id}", made.session.id)
            .replace("{question_id}", asked.json()["id"])
            .replace("{card_id}", card.json()["id"])
            .replace("{lang}", "hi")
        )
        # A moderator reads everything except the speaker's own cards, which only an admin may.
        resp = client.get(url, headers=ADMIN if "/captions" in path else MOD)
        assert resp.status_code == 200, (path, resp.text)
        assert made.stream_key not in resp.text, path


def test_rotating_the_key_gives_a_new_one_and_retires_the_old(client) -> None:
    made = _schedule(client)
    rotated = SatsangSessionCreated.model_validate(
        client.post(f"/sessions/{made.session.id}/key", headers=MOD).json()
    )
    assert rotated.stream_key != made.stream_key
    assert _publish(client, made).status_code == 403  # the old key is dead
    assert _publish(client, rotated).status_code == 200


def test_only_a_moderator_cancels_or_ends(client) -> None:
    made = _schedule(client)
    assert client.post(f"/sessions/{made.session.id}/cancel", headers=ELDER).status_code == 403
    assert client.post(f"/sessions/{made.session.id}/end", headers=ELDER).status_code == 403


def test_the_speaker_or_a_moderator_may_rekey_and_anyone_else_is_told_it_does_not_exist(
    client,
) -> None:
    """404, not 403, matching the real gateway (and app/media.py for held audio): a 403 would
    confirm that a guessable id is a real satsang. Indistinguishable from a missing one, body too."""
    made = _schedule(client)
    speaker = {"X-Mock-User-Id": "user-swami-1"}
    assert client.post(f"/sessions/{made.session.id}/key", headers=speaker).status_code == 200
    assert client.post(f"/sessions/{made.session.id}/key", headers=MOD).status_code == 200
    stranger = client.post(f"/sessions/{made.session.id}/key", headers=ELDER)
    missing = client.post("/sessions/no-such-session/key", headers=ELDER)
    assert stranger.status_code == missing.status_code == 404
    assert stranger.json() == missing.json()


def test_a_live_satsang_cannot_be_rekeyed_and_a_moderator_can_end_it(client) -> None:
    made = _schedule(client)
    _publish(client, made)
    assert client.post(f"/sessions/{made.session.id}/key", headers=MOD).status_code == 409
    ended = SatsangSessionOut.model_validate(
        client.post(f"/sessions/{made.session.id}/end", headers=MOD).json()
    )
    assert ended.status is SatsangStatus.ENDED and ended.ended_at is not None
    # ended -> ended, and a satsang that never went on the air, cannot be ended
    assert client.post(f"/sessions/{made.session.id}/end", headers=MOD).status_code == 409
    never_live = _schedule(client, title="never live")
    assert client.post(f"/sessions/{never_live.session.id}/end", headers=MOD).status_code == 409


# --- going live ---------------------------------------------------------------------------------


def test_the_key_is_what_puts_a_satsang_on_air(client) -> None:
    made = _schedule(client)
    assert client.get("/sessions", headers=ELDER).json()["items"][0]["hls_url"] is None

    live = SatsangSessionOut.model_validate(_publish(client, made).json())
    assert live.status is SatsangStatus.LIVE and live.started_at is not None

    item = client.get("/sessions", headers=ELDER).json()["items"][0]
    assert item["status"] == "live" and item["hls_url"] == f"/hls/{made.session.id}.m3u8"


def test_a_wrong_key_is_refused_without_saying_whether_any_session_has_it(client) -> None:
    made = _schedule(client)
    resp = _publish(client, made, key="not-a-real-key")
    assert resp.status_code == 403
    assert "not found" not in resp.text.lower()


def test_only_one_satsang_is_live_at_a_time(client) -> None:
    first = _schedule(client, title="First")
    second = _schedule(client, title="Second")
    assert _publish(client, first).status_code == 200
    assert _publish(client, second).status_code == 409
    assert sum(1 for r in mock_satsang._sessions.values() if r["status"] is SatsangStatus.LIVE) == 1


def test_a_satsang_more_than_an_hour_early_is_refused_but_a_late_one_is_not(client) -> None:
    early = _schedule(client, minutes=180)
    assert _publish(client, early).status_code == 409
    late = _schedule(client, minutes=-240)  # four hours behind: still this satsang
    assert _publish(client, late).status_code == 200


def test_the_speaker_stopping_ends_it_and_frees_the_floor(client) -> None:
    first = _schedule(client, title="First")
    _publish(client, first)
    ended = SatsangSessionOut.model_validate(_done(client, first).json())
    assert ended.status is SatsangStatus.ENDED and ended.ended_at is not None
    second = _schedule(client, title="Second")
    assert _publish(client, second).status_code == 200


def test_a_live_satsang_cannot_be_cancelled_and_an_ended_one_needs_no_key(client) -> None:
    made = _schedule(client)
    _publish(client, made)
    assert client.post(f"/sessions/{made.session.id}/cancel", headers=MOD).status_code == 409
    _done(client, made)
    assert client.post(f"/sessions/{made.session.id}/key", headers=MOD).status_code == 409


# --- what each audience is shown ----------------------------------------------------------------


def test_an_elder_sees_what_is_coming_what_is_on_and_what_was_called_off(client) -> None:
    coming = _schedule(client, minutes=120, title="Coming")
    called_off = _schedule(client, minutes=90, title="Called off")
    client.post(f"/sessions/{called_off.session.id}/cancel", headers=MOD)
    done = _schedule(client, minutes=-5, title="Already finished")
    _publish(client, done)
    _done(client, done)

    titles = [i["title"] for i in client.get("/sessions", headers=ELDER).json()["items"]]
    assert "Already finished" not in titles  # the archive is a separate feature
    assert titles == ["Called off", "Coming"]  # soonest first
    assert coming.session.id


def test_the_console_sees_every_status_and_a_stranger_cannot(client) -> None:
    made = _schedule(client)
    client.post(f"/sessions/{made.session.id}/cancel", headers=MOD)
    console = SatsangSessionAdminList.model_validate(
        client.get("/sessions/manage", headers=ADMIN).json()
    )
    assert [s.status for s in console.items] == [SatsangStatus.CANCELLED]
    assert client.get("/sessions/manage", headers=ELDER).status_code == 403


def test_a_session_that_does_not_exist_is_404(client) -> None:
    assert client.post("/sessions/nope/cancel", headers=MOD).status_code == 404
    assert client.post("/sessions/nope/key", headers=MOD).status_code == 404


# --- one satsang by id (contracts 0.11.0, OPEN_QUESTIONS #48) -----------------------------------


def _one(client, session_id: str, headers=ELDER):
    resp = client.get(f"/sessions/{session_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    return SatsangSessionPublic.model_validate(resp.json())


def test_one_satsang_by_id_is_the_same_elder_shape_the_list_gives(client) -> None:
    made = _schedule(client)
    listed = client.get("/sessions", headers=ELDER).json()["items"][0]
    resp = client.get(f"/sessions/{made.session.id}", headers=ELDER)
    assert resp.status_code == 200, resp.text
    assert resp.json() == listed
    raw = json.dumps(resp.json())
    for leaked in ("stream_key", "speaker_user_id", "reminder_sent_at", "created_by", "ingest_url"):
        assert leaked not in raw, leaked


def test_one_satsang_by_id_follows_it_on_air_and_off_which_the_list_cannot(client) -> None:
    """#48: the listen screen used to infer "ended" from the satsang vanishing from the list. The
    single read says so: `ended`, and no playlist."""
    made = _schedule(client, minutes=-1)
    assert _one(client, made.session.id).hls_url is None
    _publish(client, made)
    live = _one(client, made.session.id)
    assert live.status is SatsangStatus.LIVE
    assert live.hls_url == f"/hls/{made.session.id}.m3u8"
    _done(client, made)
    ended = _one(client, made.session.id)
    assert ended.status is SatsangStatus.ENDED and ended.hls_url is None
    assert made.session.id not in [i["id"] for i in client.get("/sessions").json()["items"]]


def test_one_satsang_by_id_says_when_it_was_called_off(client) -> None:
    made = _schedule(client)
    client.post(f"/sessions/{made.session.id}/cancel", headers=MOD)
    assert _one(client, made.session.id).status is SatsangStatus.CANCELLED


def test_one_satsang_by_id_that_does_not_exist_or_is_malformed_is_404(client) -> None:
    _schedule(client)
    assert client.get(f"/sessions/{uuid.uuid4()}", headers=ELDER).status_code == 404
    assert client.get("/sessions/not-a-uuid", headers=ELDER).status_code == 404


def test_the_single_read_does_not_swallow_the_console_listing(client) -> None:
    """`/sessions/manage` and `/sessions/{id}` share a prefix: the console listing must still be the
    console listing (and still refuse an elder), not a lookup of a satsang called "manage"."""
    _schedule(client)
    assert client.get("/sessions/manage", headers=ELDER).status_code == 403
    assert "items" in client.get("/sessions/manage", headers=MOD).json()


# --- the audit trail (contracts 0.11.0) ---------------------------------------------------------


def _audit(client) -> list:
    resp = client.get("/admin/actions", headers=ADMIN)
    assert resp.status_code == 200, resp.text
    return AdminActionsOut.model_validate(resp.json()).items


def test_scheduling_rekeying_cancelling_and_ending_each_write_one_audit_row(client) -> None:
    cancelled = _schedule(client, title="Called off")
    client.post(f"/sessions/{cancelled.session.id}/key", headers=MOD)
    assert client.post(f"/sessions/{cancelled.session.id}/cancel", headers=MOD).status_code == 200
    ended = _schedule(client, title="Went ahead")
    assert _publish(client, ended).status_code == 200
    assert client.post(f"/sessions/{ended.session.id}/end", headers=ADMIN).status_code == 200

    rows = list(reversed(_audit(client)))  # oldest first
    assert [(r.action.value, r.target_id, r.admin_id) for r in rows] == [
        ("session.create", cancelled.session.id, "moderator-1"),
        ("session.rotate_key", cancelled.session.id, "moderator-1"),
        ("session.cancel", cancelled.session.id, "moderator-1"),
        ("session.create", ended.session.id, "moderator-1"),
        ("session.end", ended.session.id, "admin-1"),
    ]
    assert {r.target_type for r in rows} == {"session"}
    assert rows[0].details["title"] == "Called off"
    assert rows[2].details["reminder_sent"] is False


def test_a_speaker_rekeying_their_own_satsang_is_audited_as_theirs(client) -> None:
    made = _schedule(client)
    speaker = {"X-Mock-User-Id": "user-swami-1"}
    assert client.post(f"/sessions/{made.session.id}/key", headers=speaker).status_code == 200
    rotated = _audit(client)[0]
    assert rotated.action.value == "session.rotate_key"
    assert rotated.admin_id == "user-swami-1"
    assert rotated.details["by"] == "speaker"


def test_the_rtmp_servers_own_hooks_are_not_audited(client) -> None:
    """Going on air and the stream stopping are the ingest server's calls, not a person's."""
    made = _schedule(client)
    assert _publish(client, made).status_code == 200
    assert _done(client, made).status_code == 200
    assert [r.action.value for r in _audit(client)] == ["session.create"]


def test_no_audit_row_holds_a_stream_key_or_an_ingest_url(client) -> None:
    """Every admin can read the log; the key is shown once, to whoever scheduled or re-keyed."""
    made = _schedule(client)
    rotated = SatsangSessionCreated.model_validate(
        client.post(f"/sessions/{made.session.id}/key", headers=MOD).json()
    )
    client.post(f"/sessions/{made.session.id}/cancel", headers=MOD)
    log = client.get("/admin/actions", headers=ADMIN).text
    for secret in (made.stream_key, made.ingest_url, rotated.stream_key, rotated.ingest_url):
        assert secret not in log

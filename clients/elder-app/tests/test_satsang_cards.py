"""assets/satsang_cards.js: the listener's reader of the speaker's cards, run for real under Node
against a scripted gateway and a clock the test controls.

What these pin, all about the script, none about a real phone:

- one short read about every 4 s (not faster), only while the satsang is live, with the ETag sent
  back so an unchanged card costs a 304 (W12-5);
- a card waits out its hold-back (`visible_in_s`) before it is shown, and comes down by itself
  when its time is up (W12-6, W12-7);
- a dropped connection leaves the card on the screen, and the next good read replaces it;
- a listener who arrives late gets the card that is current, for what is left of its time;
- the sound is only ever started by a tap, and never touches the satsang's own <audio> (W12-3).

NOT checked here: a real browser, a real phone, the Telugu and Hindi wording (cards.py).
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
RUNNER = HERE / "satsang_cards_runner.js"

ME = {"satsandesh_my_id": "me-123"}
STATUS = {"call": "status"}


def run(steps, **scenario):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the card reader tests did NOT run")
    proc = subprocess.run(
        [node, str(RUNNER)],
        input=json.dumps({"local": ME, "steps": steps, **scenario}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=dict(os.environ),
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = json.loads(proc.stdout)
    assert "error" not in out, out["error"]
    return out


def wait(ms):
    return {"advance_ms": ms}


def card(text="Be steady.", visible=0, expires=120, **extra):
    body = {
        "id": "c-1",
        "text": text,
        "language": "te",
        "in_your_language": True,
        "translation_pending": False,
        "degraded": False,
        "audio_url": None,
        "posted_at": "2026-12-23T10:00:00Z",
        "visible_in_s": visible,
        "expires_in_s": expires,
        **extra,
    }
    return body


def current(c=None, status="live", etag='"a"'):
    return {
        "status": 200,
        "body": {"session_status": status, "card": c},
        "headers": {"etag": etag},
    }


NOT_MODIFIED = {"status": 304, "headers": {"etag": '"a"'}}


def shown(out, i):
    return out["results"][i]["card"]


def test_it_reads_the_current_card_with_the_listeners_own_id_and_shows_it():
    out = run([STATUS, wait(100), STATUS], fetches=[current(card())])
    assert out["calls"][0]["url"] == "http://gw/sessions/s-1/captions/current"
    assert out["calls"][0]["headers"]["Authorization"] == "Bearer me-123"
    assert shown(out, 2)["text"] == "Be steady."


def test_the_language_is_sent_only_when_the_person_has_chosen_one():
    chosen = json.dumps({"lang": "hi", "locked": True})
    out = run([STATUS], fetches=[current()], local={**ME, "sat_prefs": chosen})
    assert out["calls"][0]["url"].endswith("/captions/current?lang=hi")
    unchosen = json.dumps({"lang": "te"})
    out = run([STATUS], fetches=[current()], local={**ME, "sat_prefs": unchosen})
    assert "lang=" not in out["calls"][0]["url"]


def test_it_reads_about_every_four_seconds_and_no_faster():
    out = run(
        [STATUS, wait(2500), STATUS, wait(1400), STATUS, wait(2500), STATUS],
        fetches=[current(card()), NOT_MODIFIED, NOT_MODIFIED],
        random=0.5,
    )
    # 0 s: first read; 2.5 s and 3.9 s: too soon; 6.4 s: the second
    assert len(out["calls"]) == 2


def test_the_etag_is_sent_back_and_a_304_keeps_the_card():
    out = run(
        [STATUS, wait(100), STATUS, wait(5500), STATUS, wait(100), STATUS],
        fetches=[current(card()), NOT_MODIFIED],
    )
    assert "If-None-Match" not in out["calls"][0]["headers"]
    assert out["calls"][1]["headers"]["If-None-Match"] == '"a"'
    assert shown(out, 6)["text"] == "Be steady."


def test_it_does_not_read_while_the_satsang_is_not_live():
    out = run([STATUS, wait(9000), STATUS], fetches=[], live=False)
    assert out["calls"] == []
    assert out["results"][2]["card"] is None


def test_a_card_waits_out_the_hold_back_then_shows():
    """The server says it is to be seen in 15 s (the stream's delay, W12-6): the page counts, so no
    clock has to agree with the server's."""
    out = run(
        [STATUS, wait(100), STATUS, wait(14000), STATUS, wait(1000), STATUS],
        fetches=[current(card(visible=15))] + [NOT_MODIFIED] * 4,
    )
    assert shown(out, 2) is None  # 0.1 s: the stream has not got there yet
    assert shown(out, 4) is None  # 14.1 s: not yet
    assert shown(out, 6)["text"] == "Be steady."  # 15.1 s
    assert out["results"][2]["wait_s"] > 10  # the page knows a card is on its way


def test_the_card_comes_down_by_itself_when_its_time_is_up():
    out = run(
        [STATUS, wait(100), STATUS, wait(61000), STATUS, wait(61000), STATUS],
        fetches=[current(card(expires=120)), NOT_MODIFIED, NOT_MODIFIED],
    )
    assert shown(out, 2) is not None
    assert shown(out, 6) is None


def test_a_dropped_connection_keeps_the_card_and_the_next_read_replaces_it():
    out = run(
        [
            STATUS,
            wait(100),
            STATUS,
            wait(9000),
            STATUS,  # the read that fails
            wait(100),
            STATUS,
            wait(9000),
            STATUS,  # the next read
            wait(100),
            STATUS,
        ],
        fetches=[current(card("First")), {"throw": True}, current(card("Second"), etag='"b"')],
    )
    assert shown(out, 6)["text"] == "First"  # the read failed: still there
    assert out["results"][6]["note"] == "network"
    assert shown(out, 10)["text"] == "Second"
    assert out["results"][10]["note"] == ""


def test_after_a_failure_it_waits_longer_before_trying_again():
    soon = run([STATUS, wait(5100), STATUS], fetches=[{"throw": True}, current(card())])
    assert len(soon["calls"]) == 1  # 5.1 s later: still inside the longer wait
    later = run([STATUS, wait(9100), STATUS], fetches=[{"throw": True}, current(card())])
    assert len(later["calls"]) == 2


def test_a_listener_who_joins_late_gets_the_card_for_what_is_left_of_its_time():
    out = run([STATUS, wait(100), STATUS], fetches=[current(card(visible=0, expires=40))])
    assert shown(out, 2)["left_s"] <= 40


def test_when_the_satsang_ends_the_card_goes_and_reading_stops():
    out = run(
        [STATUS, wait(100), STATUS, wait(9000), STATUS, wait(9000), STATUS],
        fetches=[current(card()), current(None, status="ended", etag='"z"')],
    )
    assert out["results"][6]["ended"] is True
    assert out["results"][6]["card"] is None
    assert len(out["calls"]) == 2


def test_a_refused_identity_is_a_note_not_a_crash():
    out = run([STATUS, wait(100), STATUS], fetches=[{"status": 401, "body": {"detail": "no"}}])
    assert out["results"][2]["note"] == "no_identity"
    out = run([STATUS, wait(100), STATUS], local={}, fetches=[])
    assert out["results"][2]["note"] == "no_identity" and out["calls"] == []


def test_a_card_that_is_being_translated_says_so_and_keeps_the_speakers_words():
    c = card(in_your_language=False, translation_pending=True, language="en", text="Be steady.")
    out = run([STATUS, wait(100), STATUS], fetches=[current(c)])
    got = shown(out, 2)
    assert got["pending"] is True and got["in_your_language"] is False
    assert got["text"] == "Be steady."


def test_a_session_change_throws_the_old_card_away():
    out = run(
        [STATUS, wait(100), STATUS, {"session": "s-2"}, STATUS],
        fetches=[current(card("Old")), current(None, etag='"n"')],
    )
    assert shown(out, 2)["text"] == "Old"
    assert shown(out, 4) is None
    assert out["calls"][1]["url"] == "http://gw/sessions/s-2/captions/current"


def test_when_a_card_runs_out_it_asks_at_once_what_comes_next_not_at_the_next_turn():
    """The speaker replaced it (or took it down): the gateway keeps it on listeners' screens until
    the new one is due and the poll is the only way to hear that, so the poll is not left waiting
    for its turn at the moment the card ends."""
    out = run(
        [STATUS, wait(3600), STATUS, wait(100), STATUS],
        fetches=[current(card("One", expires=3), etag='"a"'), current(card("Two"), etag='"b"')],
        random=0.5,
    )
    # the first read is at 0 s, the next scheduled one would be at 4 s; the card ended at 3 s
    assert len(out["calls"]) == 2
    assert shown(out, 4)["text"] == "Two"


def test_that_early_ask_is_made_once_per_card_not_every_second():
    out = run(
        [STATUS, wait(3600), STATUS, wait(1000), STATUS, wait(1000), STATUS],
        fetches=[current(card("One", expires=3)), NOT_MODIFIED, NOT_MODIFIED],
        random=0.5,
    )
    # 0 s: first read; 3.6 s: the card has ended, one early ask (a 304: nothing new);
    # 4.6 s and 5.6 s: back to the normal turn, which is 4 s after the early ask
    assert len(out["calls"]) == 2


# --- the sound -----------------------------------------------------------------------------


def with_audio():
    return card(audio_url="/sessions/s-1/captions/c-1/audio/te")


def test_the_sound_is_fetched_with_the_id_but_never_played_by_itself():
    out = run(
        [STATUS, wait(100), STATUS, {"fire_timers": True}, wait(100), STATUS],
        fetches=[current(with_audio()), {"status": 200, "blob": True}],
    )
    assert out["calls"][1]["url"] == "http://gw/sessions/s-1/captions/c-1/audio/te"
    assert out["calls"][1]["headers"]["Authorization"] == "Bearer me-123"
    assert not any(line.startswith("audio.play") for line in out["log"])
    assert out["results"][5]["card"]["audio"] == "ready"


def test_a_tap_plays_it_and_a_second_tap_stops_it():
    out = run(
        [
            STATUS,
            wait(100),
            STATUS,
            {"fire_timers": True},
            wait(100),
            STATUS,
            {"call": "play"},
            STATUS,
            {"call": "stop"},
            STATUS,
        ],
        fetches=[current(with_audio()), {"status": 200, "blob": True}],
    )
    assert any(line.startswith("audio.play") for line in out["log"])
    assert out["results"][7]["card"]["audio"] == "playing"
    assert "audio.pause" in out["log"]
    assert out["results"][9]["card"]["audio"] == "ready"


def test_a_card_without_sound_offers_none():
    out = run([STATUS, wait(100), STATUS], fetches=[current(card())])
    assert shown(out, 2)["audio"] == "none"


def test_a_sound_that_cannot_be_fetched_is_said_to_have_failed():
    out = run(
        [STATUS, wait(100), STATUS, {"fire_timers": True}, wait(100), STATUS],
        fetches=[current(with_audio()), {"status": 404, "body": {}}],
    )
    assert out["results"][5]["card"]["audio"] == "failed"

"""assets/satsang_player.js: the satsang listener's player, run for real under Node.

The file is plain JavaScript on purpose (not a string in Python), so these tests load the very
file the browser loads. It is driven against a fake audio element, a fake `Hls` class that the
test can fire events into, and a clock the test moves: nothing sleeps, nothing touches a network.
If Node is missing the tests are SKIPPED, which pytest prints; they are not silently passing.

What the player is responsible for, and these tests pin:

- **It starts inside the tap.** `play()` must call `audio.play()` synchronously: iOS Safari
  refuses to start audio that is not requested during a touch, and a round trip through the
  Reflex server would lose it. (Whether a real iPhone accepts it was NOT checked: no iPhone was
  available.)
- **It reports what it knows and nothing more:** idle, connecting, playing, stalled, failed, with
  how long it has been waiting and why it failed. The words the elder reads are chosen elsewhere.
- **It keeps trying** when the network drops mid-discourse, and it gives up only for a reason a
  retry cannot fix (a stream that never loaded, a browser that cannot play it).
- **It tells "never loaded" from "dropped".** A manifest that fails before any sound is the
  signature of a phone that does not trust the site's certificate (or has no route), and is
  reported as `unreachable` so the screen can say so; the same failure after sound is a drop,
  and is retried.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
RUNNER = HERE / "satsang_player_runner.js"
PLAYER = HERE.parent / "assets" / "satsang_player.js"

URL = "https://stream.example/hls/abc.m3u8"
MANIFEST_FATAL = {"fatal": True, "type": "networkError", "details": "manifestLoadError"}
NETWORK_FATAL = {"fatal": True, "type": "networkError", "details": "fragLoadError"}
MEDIA_FATAL = {"fatal": True, "type": "mediaError", "details": "bufferAppendError"}
OTHER_FATAL = {"fatal": True, "type": "otherError", "details": "internalException"}
NON_FATAL = {"fatal": False, "type": "networkError", "details": "fragLoadError"}


def run(steps, **scenario):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the player tests did NOT run")
    payload = {"hls": "supported", "native": False, "steps": steps, **scenario}
    proc = subprocess.run(
        [node, str(RUNNER)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=dict(os.environ),
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = json.loads(proc.stdout)
    assert "error" not in out, out["error"]
    return out


def play(*after):
    return [{"call": "play"}, *after]


def snap():
    return {"call": "status"}


def test_the_player_is_a_plain_file_the_browser_loads():
    assert PLAYER.is_file()
    source = PLAYER.read_text(encoding="utf8")
    assert "window.satsang" in source or "root.satsang" in source
    assert "localStorage" not in source and "sessionStorage" not in source  # it stores nothing


def test_before_anything_is_tapped_it_is_idle():
    out = run([snap()])
    assert out["results"][0] == {"status": "idle", "waiting_s": 0, "error_kind": ""}


def test_a_tap_starts_audio_inside_the_tap_not_later():
    out = run(play())
    # in this order, all during the one call: nothing waits for the network or the server
    assert out["log"] == [
        "Hls.new",
        f"hls.loadSource:{URL}",
        "hls.attachMedia:true",
        "audio.play",
    ]
    assert out["final"]["status"] == "connecting"


def test_sound_arriving_means_playing_and_waiting_resets():
    out = run(play({"audio": "playing"}, {"advance_s": 5}, snap()))
    assert out["results"][-1] == {"status": "playing", "waiting_s": 0, "error_kind": ""}


def test_a_stall_after_sound_counts_up_and_clears_when_sound_returns():
    out = run(
        play(
            {"audio": "playing"},
            {"audio": "waiting"},
            {"advance_s": 9},
            snap(),
            {"advance_s": 30},
            snap(),
            {"audio": "playing"},
            snap(),
        )
    )
    first, second, cleared = [r for r in out["results"] if r is not None]
    assert (first["status"], first["waiting_s"]) == ("stalled", 9)
    assert (second["status"], second["waiting_s"]) == ("stalled", 39)
    assert (cleared["status"], cleared["waiting_s"]) == ("playing", 0)


def test_a_stall_event_is_ignored_before_any_sound_it_is_just_connecting():
    out = run(play({"audio": "waiting"}, {"advance_s": 3}, snap()))
    assert out["results"][-1]["status"] == "connecting"


def test_connecting_with_no_sound_reports_how_long_it_has_been_trying():
    out = run(play({"advance_s": 21}, snap()))
    assert out["results"][-1] == {"status": "connecting", "waiting_s": 21, "error_kind": ""}


def test_a_stream_that_never_loads_is_reported_unreachable_and_stops_trying():
    out = run(play({"hls": ["x", MANIFEST_FATAL]}, snap()))
    assert out["results"][-1] == {"status": "failed", "waiting_s": 0, "error_kind": "unreachable"}
    assert out["hls"] == [{"destroyed": True}]


def test_a_manifest_timeout_before_any_sound_is_also_unreachable():
    timeout = {"fatal": True, "type": "networkError", "details": "manifestLoadTimeOut"}
    out = run(play({"hls": ["x", timeout]}, snap()))
    assert out["results"][-1]["error_kind"] == "unreachable"


def test_a_network_failure_after_sound_is_a_drop_and_is_retried_not_given_up_on():
    out = run(play({"audio": "playing"}, {"hls": ["x", NETWORK_FATAL]}, {"advance_s": 2}, snap()))
    assert out["results"][-1]["status"] == "stalled"
    assert out["log"].count("hls.startLoad") == 1
    assert out["hls"] == [{"destroyed": False}]


def test_after_five_quick_retries_it_keeps_trying_on_a_timer_instead_of_giving_up():
    errors = [{"hls": ["x", NETWORK_FATAL]}] * 7
    out = run(play({"audio": "playing"}, *errors, snap()))
    assert out["results"][-1]["status"] == "stalled"  # never "failed": the speaker may come back
    assert out["log"].count("hls.startLoad") == 5
    assert out["timers"] == [5000]  # one retry is scheduled
    after = run(play({"audio": "playing"}, *errors, {"fire_timers": True}))
    assert after["log"].count("hls.startLoad") == 6  # and the timer really retries


def test_a_manifest_failure_after_sound_is_a_drop_not_an_unreachable_stream():
    """ "Never loaded" is only ever said about a stream that never produced sound."""
    out = run(play({"audio": "playing"}, {"hls": ["x", MANIFEST_FATAL]}, snap()))
    assert out["results"][-1]["status"] == "stalled"
    assert out["log"].count("hls.startLoad") == 1


def test_a_network_failure_before_any_sound_is_still_connecting_and_is_retried():
    out = run(play({"hls": ["x", NETWORK_FATAL]}, {"advance_s": 2}, snap()))
    assert out["results"][-1] == {"status": "connecting", "waiting_s": 2, "error_kind": ""}
    assert out["log"].count("hls.startLoad") == 1


def test_a_second_stall_counts_from_its_own_start_not_from_the_first():
    out = run(
        play(
            {"audio": "playing"},
            {"audio": "waiting"},
            {"advance_s": 40},
            {"audio": "playing"},
            {"advance_s": 100},
            {"audio": "waiting"},
            {"advance_s": 3},
            snap(),
        )
    )
    assert out["results"][-1]["waiting_s"] == 3


def test_a_non_fatal_error_is_left_to_the_player_to_absorb():
    out = run(play({"audio": "playing"}, {"hls": ["x", NON_FATAL]}, snap()))
    assert out["results"][-1]["status"] == "playing"
    assert "hls.startLoad" not in out["log"]


def test_a_media_error_is_recovered_a_few_times_then_reported():
    out = run(play({"audio": "playing"}, *([{"hls": ["x", MEDIA_FATAL]}] * 4), snap()))
    assert out["log"].count("hls.recoverMediaError") == 3
    assert out["results"][-1] == {"status": "failed", "waiting_s": 0, "error_kind": "media"}


def test_any_other_fatal_error_is_reported_as_other():
    out = run(play({"hls": ["x", OTHER_FATAL]}, snap()))
    assert out["results"][-1]["error_kind"] == "other"


def test_a_browser_without_hls_js_support_uses_native_hls():
    out = run(play({"audio": "playing"}, snap()), hls="unsupported", native=True)
    assert out["audio_src"] == URL
    assert "Hls.new" not in out["log"] and out["log"].count("audio.play") == 1
    assert out["results"][-1]["status"] == "playing"


def test_a_native_error_before_sound_is_unreachable():
    """On an iPhone the media stack, not the page, fetches the stream, and it does not honour a
    certificate warning the page was let through: this is how an untrusted certificate shows up
    there."""
    out = run(play({"audio": "error"}, snap()), hls="unsupported", native=True)
    assert out["results"][-1] == {"status": "failed", "waiting_s": 0, "error_kind": "unreachable"}


def test_a_native_error_after_sound_is_retried():
    out = run(
        play({"audio": "playing"}, {"audio": "error"}, snap()), hls="unsupported", native=True
    )
    assert out["results"][-1]["status"] == "stalled"
    assert out["timers"] == [3000]


def test_a_browser_that_cannot_play_hls_at_all_says_so():
    out = run(play(snap()), hls="unsupported", native=False)
    assert out["results"][-1] == {"status": "failed", "waiting_s": 0, "error_kind": "unsupported"}


def test_no_audio_element_or_no_stream_address_is_a_failure_not_a_crash():
    assert run(play(snap()), no_audio=True)["results"][-1]["error_kind"] == "no_stream"
    assert run(play(snap()), no_url=True)["results"][-1]["error_kind"] == "no_stream"


def test_a_tap_the_browser_refuses_is_reported_as_blocked():
    out = run(play({"advance_s": 1}, snap()), play_rejects="NotAllowedError")
    assert out["results"][-1] == {"status": "failed", "waiting_s": 0, "error_kind": "blocked"}


def test_stopping_tears_everything_down_and_goes_idle():
    out = run(play({"audio": "playing"}, {"call": "stop"}, snap()))
    assert out["results"][-1] == {"status": "idle", "waiting_s": 0, "error_kind": ""}
    assert out["hls"] == [{"destroyed": True}]
    assert "audio.pause" in out["log"]
    assert out["audio_src"] == ""


def test_a_late_event_after_stop_changes_nothing():
    out = run(
        play(
            {"audio": "playing"}, {"call": "stop"}, {"audio": "waiting"}, {"advance_s": 50}, snap()
        )
    )
    assert out["results"][-1]["status"] == "idle"


def test_tapping_twice_replaces_the_first_player_rather_than_stacking_two():
    out = run([{"call": "play"}, {"call": "play"}, snap()])
    assert out["hls"] == [{"destroyed": True}, {"destroyed": False}]
    assert out["log"].count("Hls.new") == 2


def test_the_status_carries_only_three_fields_and_never_the_stream_address():
    out = run(play({"audio": "playing"}, snap()))
    assert set(out["results"][-1]) == {"status", "waiting_s", "error_kind"}
    assert URL not in json.dumps(out["results"])


# --- the satsang has ended: the last seconds are still in the buffer (OPEN_QUESTIONS #52) ---------


def listening(at=40, buffered=52):
    """Playing, `buffered - at` seconds behind what has already arrived."""
    return play({"audio": "playing"}, {"set": {"currentTime": at, "bufferedEnd": buffered}})


def tick(at=None):
    """One of the player's own timers fires; `at` is where the sound has got to by then."""
    move = [] if at is None else [{"set": {"currentTime": at}}]
    return [*move, {"advance_s": 1}, {"fire_timers": True}]


def finish():
    return {"call": "finish"}


def test_finishing_lets_the_buffered_seconds_play_instead_of_cutting_them_off():
    out = run([*listening(), finish(), *tick(41), *tick(42), snap()])
    assert out["results"][-1]["status"] == "finishing"
    assert "audio.pause" not in out["log"] and "hls.destroy" not in out["log"]


def test_it_stops_itself_once_the_sound_stops_moving():
    out = run([*listening(), finish(), *tick(52), *tick(), *tick(), *tick()])
    assert out["final"]["status"] == "idle"
    assert "audio.pause" in out["log"] and out["audio_src"] == ""
    assert out["timers"] == []  # nothing left ticking


def test_a_short_gap_while_finishing_does_not_end_it():
    out = run([*listening(), finish(), *tick(), *tick(), *tick(43), *tick(), *tick()])
    assert out["final"]["status"] == "finishing"


def test_it_never_runs_on_for_more_than_half_a_minute():
    """A satsang ended by hand while the speaker is still sending would otherwise play for ever."""
    steps = [*listening(), finish()]
    for second in range(1, 33):
        steps += tick(40 + second)
    out = run(steps)
    assert out["final"]["status"] == "idle"


def test_with_nothing_left_in_the_buffer_finishing_is_just_stopping():
    out = run([*listening(at=52, buffered=52), finish(), snap()])
    assert out["results"][-1]["status"] == "idle" and "audio.pause" in out["log"]


@pytest.mark.parametrize("before", [[], [{"audio": "waiting"}]])
def test_finishing_before_any_sound_stops_at_once(before):
    out = run(play({"set": {"bufferedEnd": 8}}, *before, finish(), snap()))
    assert out["results"][-1]["status"] == "idle"


def test_the_stream_vanishing_under_a_finishing_player_is_not_a_drop():
    """The media server removes the playlist when the speaker stops: its errors are expected."""
    out = run(
        [
            *listening(),
            finish(),
            {"hls": ["levelLoadError", NETWORK_FATAL]},
            {"hls": ["bufferAppendError", MEDIA_FATAL]},
            {"audio": "waiting"},
            snap(),
        ]
    )
    assert out["results"][-1] == {"status": "finishing", "waiting_s": 0, "error_kind": ""}
    for call in ("hls.startLoad", "hls.recoverMediaError", "hls.destroy"):
        assert call not in out["log"]


def test_the_browsers_own_hls_is_not_reloaded_while_finishing():
    out = run(
        [*listening(), finish(), {"audio": "error"}, *tick(41), snap()],
        hls="unsupported",
        native=True,
    )
    assert out["results"][-1]["status"] == "finishing"
    assert "audio.load" not in out["log"]


def test_stop_and_a_new_tap_both_end_the_finishing():
    out = run([*listening(), finish(), {"call": "stop"}, snap(), *tick(), snap()])
    assert [r["status"] for r in out["results"] if r] == ["idle", "idle"]
    out = run([*listening(), finish(), {"call": "play"}, *tick(), *tick(), *tick(), snap()])
    assert out["results"][-1]["status"] == "connecting"  # the old watch does not stop the new one

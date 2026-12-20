"""assets/satsang_ask.js: hold to ask, run for real under Node against a fake microphone.

What these pin, all about the script, none about a real phone:

- press and hold records, release uploads and asks; nothing is sent for a press that was too short,
  cancelled, or released before the microphone was ready;
- the recording stops by itself at 20 s;
- the asker's status is read at most every 8 s, and only while there is something to learn (D8);
- the satsang's own <audio> is never paused, muted or turned down by this script.

What a real browser does with the audio while the microphone is open is NOT checked here: a fake
audio element cannot duck. That is measured in a real browser and said in the gate document.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
RUNNER = HERE / "satsang_ask_runner.js"
ASSET = HERE.parent / "assets" / "satsang_ask.js"

ME = {"satsandesh_my_id": "me-123"}
SPOKE_TELUGU = {**ME, "sat_prefs": json.dumps({"lang": "te", "locked": True})}
UPLOADED = {
    "status": 200,
    "body": {"uri": "media:abc", "format": "webm_opus", "duration_ms": 3000},
}


def asked(status="received", **extra):
    return {"status": 201, "body": {"id": "q-1", "status": status, **extra}}


def mine(*statuses):
    return {
        "status": 200,
        "body": {"items": [{"id": f"q-{i}", "status": s} for i, s in enumerate(statuses)]},
    }


def run(steps, **scenario):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the recorder tests did NOT run")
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


PRESS = {"call": "press"}
RELEASE = {"call": "release"}
GRANT = {"grant": True}
STATUS = {"call": "status"}


def wait(ms):
    return {"advance_ms": ms}


def held_for(ms):
    return [PRESS, GRANT, wait(ms), RELEASE]


def posts(out):
    return [c for c in out["calls"] if c["method"] == "POST"]


def test_holding_and_releasing_uploads_the_recording_and_asks_with_it():
    out = run(held_for(3000) + [STATUS], fetches=[UPLOADED, asked()], local=SPOKE_TELUGU)
    upload, ask = posts(out)
    assert upload["url"] == "http://gw/media?format=webm_opus&duration_ms=3000"
    assert upload["headers"]["Authorization"] == "Bearer me-123"
    assert upload["body"] == {"blob_type": "audio/webm;codecs=opus", "size": 4000}
    assert ask["url"] == "http://gw/sessions/s-1/questions"
    assert ask["headers"]["Authorization"] == "Bearer me-123"
    assert ask["body"] == {
        "media_ref": {"uri": "media:abc", "format": "webm_opus", "duration_ms": 3000},
        "source_lang": "te",
    }
    now = out["results"][-1]
    assert now["state"] == "idle" and now["note"] == ""
    assert now["question"]["status"] == "received" and now["lang"] == "te"
    assert "track.stop" in out["log"], "the microphone must be released after sending"


def test_a_language_the_person_has_not_chosen_is_not_declared():
    prefs = {**ME, "sat_prefs": json.dumps({"lang": "hi", "locked": False})}
    out = run(held_for(3000) + [STATUS], fetches=[UPLOADED, asked()], local=prefs)
    assert "source_lang" not in posts(out)[1]["body"]
    assert out["results"][-1]["lang"] == "hi", "the words are still in Hindi"


def test_the_id_is_only_ever_a_header():
    out = run(held_for(3000), fetches=[UPLOADED, asked()])
    for call in out["calls"]:
        assert "me-123" not in call["url"] and "me-123" not in json.dumps(call["body"])
    assert not [line for line in out["log"] if line.startswith("localStorage.setItem")]


def test_while_the_button_is_held_it_says_it_is_recording_and_for_how_long():
    out = run([PRESS, STATUS, GRANT, wait(4000), STATUS])
    assert out["results"][1]["state"] == "starting"
    assert out["results"][-1]["state"] == "recording" and out["results"][-1]["seconds"] == 4
    assert posts(out) == [], "nothing is sent while the button is held"


def test_a_press_too_short_to_hold_a_question_sends_nothing():
    out = run(held_for(400) + [STATUS])
    assert posts(out) == []
    assert out["results"][-1]["note"] == "too_short" and out["results"][-1]["state"] == "idle"
    assert "track.stop" in out["log"]


def test_letting_go_before_the_microphone_was_ready_records_nothing():
    """The first time, the browser asks for permission while the finger is still down."""
    out = run([PRESS, RELEASE, GRANT, STATUS])
    assert out["results"][-1]["note"] == "press_again" and out["results"][-1]["state"] == "idle"
    assert "recorder.start" not in out["log"] and "track.stop" in out["log"]
    assert posts(out) == []


@pytest.mark.parametrize("event", ["pointerup", "pointercancel"])
def test_the_release_is_heard_even_if_the_finger_is_no_longer_on_the_button(event):
    out = run([PRESS, GRANT, wait(3000), {"window": event}, STATUS], fetches=[UPLOADED, asked()])
    if event == "pointerup":
        assert len(posts(out)) == 2
    else:  # the browser took the touch away (a scroll, a call): not a decision to send
        assert posts(out) == [] and out["results"][-1]["state"] == "idle"
    assert out["listening"] == [], "the window listeners are removed again"


def test_cancel_discards_the_recording():
    out = run([PRESS, GRANT, wait(3000), {"call": "cancel"}, STATUS])
    assert posts(out) == [] and out["results"][-1]["state"] == "idle"
    assert "track.stop" in out["log"]


def test_the_recording_stops_and_is_sent_by_itself_at_twenty_seconds():
    out = run(
        [PRESS, GRANT, STATUS, wait(20000), {"fire_timers": True}, RELEASE, STATUS],
        fetches=[UPLOADED, asked()],
    )
    assert len(posts(out)) == 2, "once, not again when the finger finally lifts"
    assert posts(out)[0]["url"].endswith("duration_ms=20000")


def test_a_second_press_while_one_is_being_recorded_is_ignored():
    out = run([PRESS, PRESS, GRANT, PRESS, wait(3000), RELEASE], fetches=[UPLOADED, asked()])
    assert len(out["constraints"]) == 1 and out["log"].count("recorder.start") == 1


def test_the_microphone_is_asked_for_with_echo_cancellation():
    """The satsang may be playing from the phone's own speaker while the elder talks."""
    out = run([PRESS, GRANT, {"call": "cancel"}])
    assert out["constraints"] == [{"audio": {"echoCancellation": True, "noiseSuppression": True}}]


def test_the_satsang_audio_is_never_paused_muted_or_reloaded():
    out = run(held_for(3000), fetches=[UPLOADED, asked()])
    assert not [line for line in out["log"] if line.startswith("satsang-audio")]
    source = ASSET.read_text(encoding="utf-8")
    assert "satsang-audio" not in source and "window.satsang." not in source


def test_firefox_records_ogg_and_says_so():
    out = run(
        held_for(3000),
        types=["audio/ogg;codecs=opus"],
        fetches=[UPLOADED, asked()],
    )
    assert "format=ogg_opus" in posts(out)[0]["url"]


@pytest.mark.parametrize("scenario", [{"types": ["audio/mp4"]}, {"no_media_devices": True}])
def test_a_phone_that_cannot_record_a_format_we_take_is_told_so_at_once(scenario):
    out = run([PRESS, STATUS], **scenario)
    assert out["results"][-1]["note"] == "unsupported" and out["results"][-1]["state"] == "idle"
    assert out["constraints"] == [] and posts(out) == []


def test_a_refused_microphone_is_said():
    out = run([PRESS, {"deny": "NotAllowedError"}, STATUS])
    assert out["results"][-1]["note"] == "no_mic" and posts(out) == []


def test_without_an_identity_nothing_is_recorded():
    out = run([PRESS, STATUS], local={})
    assert out["results"][-1]["note"] == "no_identity" and out["constraints"] == []


@pytest.mark.parametrize(
    "answer,note",
    [
        ({"status": 409, "body": {"detail": "you already have an open question"}}, "already_open"),
        ({"status": 409, "body": {"detail": "this satsang is over"}}, "over"),
        ({"status": 409, "body": {"detail": "this satsang is not yet live"}}, "over"),
        (
            {
                "status": 409,
                "body": {"detail": "the limit of questions for one satsang is reached"},
            },
            "limit",
        ),
        (
            {"status": 409, "body": {"detail": "the speaker has too many questions waiting"}},
            "limit",
        ),
        ({"status": 422, "body": {"detail": "media_ref does not refer to ..."}}, "too_long"),
        ({"status": 500, "body": {}}, "server"),
        ({"throw": True}, "network"),
    ],
)
def test_each_refusal_becomes_one_plain_note(answer, note):
    out = run(held_for(3000) + [STATUS], fetches=[UPLOADED, answer])
    assert out["results"][-1]["note"] == note and out["results"][-1]["state"] == "idle"


def test_a_failed_upload_never_asks():
    out = run(held_for(3000) + [STATUS], fetches=[{"status": 500, "body": {}}])
    assert len(posts(out)) == 1 and out["results"][-1]["note"] == "server"


def test_the_first_look_reads_the_askers_own_questions_and_shows_the_latest():
    out = run([STATUS, STATUS], fetches=[mine("answered", "queued")])
    assert out["calls"][0]["url"] == "http://gw/sessions/s-1/questions/mine"
    assert out["calls"][0]["headers"]["Authorization"] == "Bearer me-123"
    assert out["results"][0]["question"] is None
    assert out["results"][1]["question"]["status"] == "queued"
    assert len(out["calls"]) == 1


def test_an_open_question_is_read_again_only_after_eight_seconds():
    out = run(
        [STATUS, wait(7000), STATUS, wait(1500), STATUS, STATUS],
        fetches=[mine("received"), mine("queued")],
    )
    assert len(out["calls"]) == 2
    assert out["results"][-1]["question"]["status"] == "queued"


@pytest.mark.parametrize("settled", ["answered", "not_sent", "failed", "unanswered"])
def test_a_settled_question_is_not_read_again(settled):
    out = run([STATUS, wait(60000), STATUS, wait(60000), STATUS], fetches=[mine(settled)])
    assert len(out["calls"]) == 1
    assert out["results"][-1]["question"]["status"] == settled


def test_a_withdrawn_question_is_not_shown():
    out = run([STATUS, STATUS], fetches=[mine("withdrawn")])
    assert out["results"][-1]["question"] is None


def test_a_failed_look_keeps_what_was_last_known():
    out = run(
        [STATUS, wait(9000), STATUS, STATUS],
        fetches=[mine("queued"), {"throw": True}],
    )
    assert out["results"][-1]["question"]["status"] == "queued"


def test_another_satsang_starts_from_nothing():
    out = run(
        [STATUS, STATUS, {"session": "s-2"}, STATUS, STATUS],
        fetches=[mine("queued"), mine()],
    )
    assert out["results"][1]["question"]["status"] == "queued"
    assert out["results"][3]["question"] is None, "never another satsang's status"
    assert out["calls"][1]["url"] == "http://gw/sessions/s-2/questions/mine"


def marks(out):
    return [line.split("=", 1)[1] for line in out["log"] if line.startswith("data-satsang-ask=")]


def test_the_page_is_marked_at_once_so_the_button_can_change_before_the_next_poll():
    """The words come from a once-a-second poll. The colour must not wait for it: an elder has to
    see that the press was taken and when to start speaking."""
    out = run([PRESS, GRANT, wait(3000), RELEASE], fetches=[UPLOADED, asked()])
    assert marks(out) == ["starting", "recording", "sending", "idle"]


@pytest.mark.parametrize(
    "steps",
    [
        [PRESS, GRANT, {"call": "cancel"}],
        [PRESS, RELEASE, GRANT],
        [PRESS, {"deny": "NotAllowedError"}],
        held_for(300),
    ],
)
def test_the_mark_always_returns_to_idle(steps):
    assert marks(run(steps))[-1] == "idle"

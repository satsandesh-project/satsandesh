"""The "Remind me" control: assets/satsang_remind.js (run for real under Node) and its place on the
satsang list screen.

The one rule it exists to keep: the phone is asked for permission **only when the elder taps**.
Elders refuse prompts they did not ask for, and a refusal is very hard to take back.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from elder_app.pages import satsang_common as common
from elder_app.pages import satsang_listen, satsang_upcoming
from elder_app.pages.satsang_listen import SatsangListenState
from elder_app.pages.satsang_upcoming import SatsangUpcomingState

HERE = Path(__file__).parent


def run(*steps, **scenario):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the reminder script tests did NOT run")
    proc = subprocess.run(
        [node, str(HERE / "satsang_remind_runner.js")],
        input=json.dumps({"steps": list(steps), **scenario}),
        capture_output=True,
        text=True,
        encoding="utf8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = json.loads(proc.stdout)
    assert "error" not in out, out["error"]
    return out


def test_opening_the_page_asks_nothing_and_registers_nothing():
    out = run("check")
    assert out["states"] == ["off"] and out["log"] == []


def test_a_tap_asks_at_once_then_subscribes_and_tells_the_gateway():
    out = run("check", "enable")
    assert out["states"] == ["off", "on"]
    # the question is put inside the tap itself: iOS refuses one asked after a round trip
    assert out["log"].index("requestPermission") < out["log"].index("tap-returned")
    assert "register:/sw.js" in out["log"]
    assert "subscribe:userVisibleOnly=true" in out["log"]
    assert "subscribe:key_bytes=65" in out["log"]
    [post] = out["posts"]
    assert post == {
        "auth": "Bearer me-1",
        "body": {"endpoint": "https://push.example/e1", "keys": {"p256dh": "p", "auth": "a"}},
    }


@pytest.mark.parametrize("answer, state", [("denied", "denied"), ("default", "off")])
def test_a_refused_or_dismissed_prompt_is_quiet(answer, state):
    out = run("enable", answer=answer)
    assert out["states"] == [state] and out["posts"] == []
    assert not any(line.startswith("register") for line in out["log"])


@pytest.mark.parametrize(
    "scenario, state",
    [
        ({"supported": False}, "unsupported"),
        ({"identity": False}, "no_identity"),
        ({"permission": "denied"}, "denied"),
        ({"permission": "granted"}, "off"),
    ],
)
def test_what_the_page_finds_when_it_opens(scenario, state):
    out = run("check", **scenario)
    assert out["states"] == [state] and "requestPermission" not in out["log"]


def test_an_existing_subscription_reads_as_on_and_is_told_to_the_gateway_again():
    """The gateway drops a subscription the push service calls dead; opening the list restores."""
    out = run("check", permission="granted", subscription={})
    assert out["states"] == ["on"] and len(out["posts"]) == 1
    assert "requestPermission" not in out["log"]


def test_a_subscription_made_with_an_old_key_is_replaced():
    out = run("enable", permission="granted", subscription={"key": "BAAA" + "B" * 83})
    assert out["states"] == ["on"] and "unsubscribe" in out["log"]
    assert "subscribe:key_bytes=65" in out["log"]


@pytest.mark.parametrize(
    "scenario, state",
    [({"key_status": 503}, "unavailable"), ({"post_status": 500}, "failed")],
)
def test_a_server_that_cannot_is_said_calmly_not_thrown(scenario, state):
    assert run("enable", **scenario)["states"] == [state]


def test_without_an_identity_a_tap_does_not_prompt():
    out = run("enable", identity=False)
    assert out["states"] == ["no_identity"] and "requestPermission" not in out["log"]


# --- the list screen ----------------------------------------------------------------------------

STATES = ("off", "working", "on", "denied", "unsupported", "unavailable", "failed")


def screen(state, lang="en"):
    s = SatsangUpcomingState(_reflex_internal_init=True)
    s.lang, s.t = lang, common.text_for(lang)
    s.after_remind(json.dumps({"state": state}))
    return s


@pytest.mark.parametrize("lang", ["en", "te"])
@pytest.mark.parametrize("state", STATES)
def test_every_state_has_words_and_only_off_and_failed_offer_the_button(state, lang):
    s = screen(state, lang)
    assert s.remind_text == common.TEXTS[lang][f"remind_{state}"]
    assert s.remind_button is (state in ("off", "failed"))


@pytest.mark.parametrize(
    "raw", ["", "nonsense", '{"state": "checking"}', '{"state": "no_identity"}']
)
def test_until_it_knows_the_screen_says_nothing_about_reminders(raw):
    s = SatsangUpcomingState(_reflex_internal_init=True)
    s.after_remind(raw)
    assert (s.remind_text, s.remind_button) == ("", False)


def test_the_button_is_the_browsers_own_click_and_the_script_is_on_the_page():
    text = str(satsang_upcoming.page())
    assert "/satsang_remind.js" in text
    assert "window.satsangRemind.enable()" in text
    assert "satsang-remind-config" in text


@pytest.mark.parametrize("state", [s for s in STATES if s != "working"] + ["no_identity"])
def test_once_the_answer_is_settled_the_screen_stops_asking(state):
    assert screen(state).remind_waiting is False


@pytest.mark.parametrize("raw", ["", '{"state": "checking"}', '{"state": "working"}'])
def test_until_the_answer_is_settled_the_screen_keeps_asking(raw):
    s = SatsangUpcomingState(_reflex_internal_init=True)
    s.after_remind(raw)
    assert s.remind_waiting is True


def test_a_tap_starts_the_asking_again():
    s = screen("off")
    s.remind_tapped()
    assert s.remind_waiting is True
    assert "remind_tapped" in str(satsang_upcoming.page())


def test_a_new_check_is_not_answered_with_the_last_one():
    """The page's script outlives a visit: a second look must not read the first one's answer."""
    out = run("enable", "check", permission="granted")
    assert out["states"] == ["on", "on"] and out["immediate"][1] == "checking"


# --- hearing the reminder (the screen a tapped notification opens) -----------------------------

SID = "0199aaaa-1111-7000-8000-000000000001"
LOAD = ["load", SID]
SPOKEN = {"text": "సత్సంగం 30 నిమిషాల్లో", "audio": True}


def test_the_reminder_and_its_sound_are_fetched_as_the_elder_before_any_tap():
    out = run(LOAD, reminder=SPOKEN)
    assert out["reminders"][-1] == {"session": SID, "text": SPOKEN["text"], "audio": True}
    assert [p["url"] for p in out["posts"]] == [
        f"/sessions/{SID}/reminder",
        f"/sessions/{SID}/reminder/audio",
    ]
    assert {p["auth"] for p in out["posts"]} == {"Bearer me-1"}
    assert not any(line.startswith("play") for line in out["log"])


def test_hear_plays_inside_the_tap_itself():
    log = run(LOAD, "hear", reminder=SPOKEN)["log"]
    assert log.index("play:blob:audio") < log.index("tap-returned")


def test_hush_stops_it():
    assert "pause:blob:audio" in run(LOAD, "hear", "hush", reminder=SPOKEN)["log"]


@pytest.mark.parametrize(
    "scenario, held",
    [
        ({"reminder": None}, {"text": "", "audio": False}),
        ({"reminder": {"text": "t", "audio": False}}, {"text": "t", "audio": False}),
        ({"reminder": SPOKEN, "audio_status": 404}, {"text": SPOKEN["text"], "audio": False}),
        ({"reminder": SPOKEN, "identity": False}, {"text": "", "audio": False}),
    ],
)
def test_without_a_reminder_or_its_sound_no_button_is_promised(scenario, held):
    out = run(LOAD, "hear", **scenario)
    assert out["reminders"][-1] == {"session": SID, **held}
    assert not any(line.startswith("play") for line in out["log"])


def test_another_satsang_forgets_the_last_ones_reminder():
    other = SID[:-1] + "2"
    out = run(LOAD, ["load", other], "hear", reminder={"text": "t", "audio": False})
    assert out["reminders"][-1] == {"session": other, "text": "t", "audio": False}


def test_the_last_satsangs_sound_cannot_be_played_on_the_next_one():
    other = SID[:-1] + "2"
    out = run(LOAD, ["load", other], "hear", reminder=SPOKEN, silent=[other])
    assert out["reminders"][-1]["audio"] is False
    assert not any(line.startswith("play") for line in out["log"])


# --- the listen screen -------------------------------------------------------------------------


def listen(status, lang="en"):
    s = SatsangListenState(_reflex_internal_init=True)
    s.open_session(SID)
    item = {
        "id": SID,
        "title": "Gita",
        "speaker_name": "Swami Ananda",
        "status": status,
        "scheduled_start_at": "2030-01-01T10:00:00+00:00",
        "hls_url": None,
        "when": "Wednesday",
    }
    raw = json.dumps({"ok": True, "status": 200, "detail": "", "lang": lang, "items": [item]})
    return s, s.after_load(raw)


def held(text="t", audio=True, session=SID):
    return json.dumps({"session": session, "text": text, "audio": audio})


def test_a_scheduled_satsang_asks_for_its_reminder():
    s, event = listen("scheduled")
    assert f'window.satsangRemind.load("{SID}")' in str(event)
    s.after_reminder(held())
    assert (s.show_reminder, s.reminder_text, s.reminder_audio) == (True, "t", True)


@pytest.mark.parametrize("raw", ["", "nonsense", "{}", held(text=""), held(session="other")])
def test_nothing_is_shown_without_this_satsangs_reminder(raw):
    s, _ = listen("scheduled")
    s.after_reminder(raw)
    assert s.show_reminder is False


def test_once_it_is_live_the_reminder_leaves_the_screen():
    s, _ = listen("scheduled")
    s.after_reminder(held())
    s.after_load(json.dumps({"ok": True, "status": 200, "detail": "", "lang": "en", "items": []}))
    assert s.show_reminder is False


def test_the_clock_reads_the_reminder_only_while_scheduled_and_asks_again_if_it_was_not_there():
    s, _ = listen("scheduled")
    scripts = [str(s.tick("")) for _ in range(common.LIST_EVERY_TICKS)]
    assert all("reminderStatus" in script for script in scripts)
    assert (
        "satsangRemind.load(" in scripts[-1]
    )  # sent 30 minutes before: it may arrive while waiting
    live, _ = listen("live")
    assert "reminderStatus" not in str(live.tick(""))


def test_the_hear_button_is_the_browsers_own_click():
    text = str(satsang_listen.page())
    assert "/satsang_remind.js" in text and "window.satsangRemind.hear()" in text

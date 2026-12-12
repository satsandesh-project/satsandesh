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
from elder_app.pages import satsang_upcoming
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

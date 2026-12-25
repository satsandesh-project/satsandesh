"""/settings and the app-wide display script: the browser scripts run for real under Node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from elder_app import display_prefs
from elder_app.pages import settings

ID = "11111111-2222-4333-8444-555555555555"
SETTINGS = {
    "preferred_language": "te",
    "tts_on": True,
    "quiet_hours_start": "21:00:00",
    "quiet_hours_end": "06:30:00",
    "timezone": "Asia/Kolkata",
    "high_contrast": True,
    "font_scale": 160,
    "notify_direct": True,
    "notify_circle": False,
    "notify_announcements": True,
    "notify_satsang": True,
}

HARNESS = """
const vm = require("vm");
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const local = Object.assign({}, input.local), calls = [], applied = [];
const replies = input.replies.slice();
const root = { style: { fontSize: "" }, classList: {
  on: false, toggle(name, on) { if (name === "sat-hc") this.on = on; } } };
const ctx = {
  localStorage: {
    getItem: (k) => (k in local ? local[k] : null),
    setItem: (k, v) => { local[k] = String(v); },
  },
  document: { documentElement: root, head: { appendChild: () => {} },
              createElement: () => ({}) },
  Intl: { DateTimeFormat: () => ({ resolvedOptions: () => ({ timeZone: input.zone }) }) },
  fetch: async (url, opts) => {
    opts = opts || {};
    calls.push({ url, method: opts.method || "GET", auth: (opts.headers || {}).Authorization,
                 body: opts.body ? JSON.parse(opts.body) : null });
    const r = replies.shift() || { status: 200, body: {} };
    if (r.status === 0) throw new Error("network down");
    return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
  },
  JSON, Math, Number, Promise, Error,
};
ctx.window = ctx;
if (input.apply) ctx.satApplyDisplay = (s) => applied.push(s);
vm.createContext(ctx);
(async () => {
  const result = await vm.runInContext(input.script, ctx);
  await new Promise((r) => setTimeout(r, 20));
  process.stdout.write(JSON.stringify({
    result, local, calls, applied, size: root.style.fontSize, contrast: root.classList.on }));
})();
"""


def run(script, replies=(), local=None, zone="Asia/Kolkata", apply=True):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the browser-script tests did NOT run")
    payload = {
        "script": script,
        "replies": list(replies),
        "local": {"satsandesh_my_id": ID} if local is None else local,
        "zone": zone,
        "apply": apply,
    }
    proc = subprocess.run(
        [node, "-e", HARNESS],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


# --- the words ---------------------------------------------------------------------------------
def test_every_word_is_in_all_three_languages():
    for key, texts in settings.WORDS.items():
        assert len(texts) == 3 and all(t.strip() for t in texts), key


def test_telugu_and_hindi_words_are_written_in_their_own_scripts():
    for key, (te, hi, _) in settings.WORDS.items():
        assert re.search(r"[\u0C00-\u0C7F]", te), key
        assert re.search(r"[\u0900-\u097F]", hi), key


def test_a_member_sees_their_own_language_and_english_when_unsure():
    assert settings.words_for("te")["back"] == "వెనుకకు"
    assert settings.words_for("hi")["back"] == "वापस"
    assert settings.words_for("kn")["back"] == "Back"


def test_every_control_has_words():
    keys = {k for _, k in settings.TEXT_SIZES} | {k for _, k in settings.NOTIFY_FIELDS}
    assert keys <= set(settings.WORDS)


# --- saving ------------------------------------------------------------------------------------
def test_a_change_sends_only_that_field_as_the_member():
    out = run(settings.save_js({"font_scale": 160}), [{"status": 200, "body": SETTINGS}])
    call = out["calls"][0]
    assert call["method"] == "PATCH" and call["url"].endswith("/me/settings")
    assert call["auth"] == f"Bearer {ID}"
    assert call["body"] == {"font_scale": 160}
    assert json.loads(out["result"]) == SETTINGS


def test_a_saved_change_is_applied_to_the_page_at_once():
    out = run(settings.save_js({"font_scale": 160}), [{"status": 200, "body": SETTINGS}])
    assert out["applied"] == [SETTINGS]


def test_clearing_quiet_hours_sends_explicit_nulls():
    body = {"quiet_hours_start": None, "quiet_hours_end": None}
    out = run(settings.save_js(body), [{"status": 200, "body": SETTINGS}])
    assert out["calls"][0]["body"] == body


def test_quiet_hours_send_the_phones_time_zone_too():
    body = {"quiet_hours_start": "21:00:00"}
    out = run(
        settings.save_js(body, with_zone=True),
        [{"status": 200, "body": SETTINGS}],
        zone="Asia/Kolkata",
    )
    assert out["calls"][0]["body"] == {**body, "timezone": "Asia/Kolkata"}


def test_other_changes_do_not_send_a_time_zone():
    out = run(settings.save_js({"tts_on": False}), [{"status": 200, "body": SETTINGS}])
    assert "timezone" not in out["calls"][0]["body"]


def test_an_unknown_zone_name_does_not_lose_the_quiet_hours():
    body = {"quiet_hours_start": "21:00:00"}
    replies = [{"status": 422, "body": {}}, {"status": 200, "body": SETTINGS}]
    out = run(settings.save_js(body, with_zone=True), replies, zone="Mars/Base")
    assert [c["body"] for c in out["calls"]] == [{**body, "timezone": "Mars/Base"}, body]
    assert json.loads(out["result"]) == SETTINGS


@pytest.mark.parametrize(
    ("status", "result"), [(422, "error:422"), (500, "error:500"), (0, "error:network")]
)
def test_a_failed_save_says_why_and_applies_nothing(status, result):
    out = run(settings.save_js({"tts_on": False}), [{"status": status, "body": {}}])
    assert out["result"] == result and out["applied"] == []


def test_without_a_signed_in_member_nothing_is_sent():
    out = run(settings.save_js({"tts_on": False}), local={})
    assert out["result"] == "error:signin" and out["calls"] == []


# --- loading -----------------------------------------------------------------------------------
def test_loading_returns_the_members_settings_and_applies_the_display():
    out = run(settings.load_js(), [{"status": 200, "body": SETTINGS}])
    assert out["calls"][0]["method"] == "GET" and out["calls"][0]["auth"] == f"Bearer {ID}"
    assert json.loads(out["result"]) == {**SETTINGS, "phone": {}} and out["applied"] == [SETTINGS]


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_member_is_asked_to_sign_in(status):
    assert run(settings.load_js(), [{"status": status, "body": {}}])["result"] == "signin"


def test_loading_with_no_member_asks_to_sign_in_without_calling_the_gateway():
    out = run(settings.load_js(), local={})
    assert out["result"] == "signin" and out["calls"] == []


@pytest.mark.parametrize("status", [0, 500])
def test_a_server_failure_loads_nothing(status):
    assert run(settings.load_js(), [{"status": status, "body": {}}])["result"] == ""


# --- the state ---------------------------------------------------------------------------------
def _state():
    return settings.SettingsState(_reflex_internal_init=True)


def test_loaded_settings_fill_the_page():
    state = _state()
    state.on_loaded(json.dumps(SETTINGS))
    assert (state.lang, state.font_scale, state.high_contrast) == ("te", 160, True)
    assert (state.quiet_start, state.quiet_end) == ("21:00", "06:30")
    assert state.notify_circle is False and state.notify_direct is True
    assert state.status == ""


def test_unset_quiet_hours_show_blank():
    state = _state()
    state.on_loaded(json.dumps({**SETTINGS, "quiet_hours_start": None, "quiet_hours_end": None}))
    assert (state.quiet_start, state.quiet_end) == ("", "")


def test_save_results_become_plain_statuses():
    state = _state()
    state.on_saved(json.dumps(SETTINGS))
    assert state.status == "saved" and state.font_scale == 160
    for result, status in [
        ("error:422", "invalid"),
        ("error:500", "error"),
        ("error:network", "error"),
        ("error:signin", "signin"),
    ]:
        state.on_saved(result)
        assert state.status == status


def test_load_failures_show_a_status():
    state = _state()
    state.on_loaded("signin")
    assert state.status == "signin"
    state.on_loaded("")
    assert state.status == "error"


def test_a_change_shows_at_once_and_marks_saving():
    state = _state()
    state.pick_size(200)
    assert state.font_scale == 200 and state.status == "wait"
    state.toggle_contrast()
    assert state.high_contrast is True
    state.toggle_tts()
    assert state.tts_on is False
    state.toggle_autoplay()
    assert state.autoplay is True
    state.toggle_notify("notify_satsang")
    assert state.notify_satsang is False
    state.clear_quiet()
    assert (state.quiet_start, state.quiet_end) == ("", "")


def test_only_the_four_notification_fields_can_be_toggled():
    state = _state()
    assert state.toggle_notify("font_scale") is None and state.font_scale == 100


def test_time_values_travel_as_the_gateway_writes_them():
    assert settings._wire("21:00") == "21:00:00" and settings._wire("") is None
    assert settings._hhmm("06:30:00") == "06:30" and settings._hhmm(None) == ""


# --- the display script on every page -----------------------------------------------------------
def test_the_saved_size_and_colours_apply_before_anything_loads():
    local = {
        "satsandesh_my_id": "",
        "sat_display": json.dumps({"font_scale": 160, "high_contrast": True}),
    }
    out = run(display_prefs.display_script(), local=local, apply=False)
    assert out["size"] == "160%" and out["contrast"] is True and out["calls"] == []


def test_normal_size_leaves_the_page_alone():
    out = run(display_prefs.display_script(), local={}, apply=False)
    assert out["size"] == "" and out["contrast"] is False


def test_the_gateways_answer_is_applied_and_remembered():
    out = run(display_prefs.display_script(), [{"status": 200, "body": SETTINGS}], apply=False)
    assert out["size"] == "160%" and out["contrast"] is True
    assert json.loads(out["local"]["sat_display"]) == {
        "font_scale": 160,
        "high_contrast": True,
        "data_saver": False,
    }
    assert out["calls"][0]["auth"] == f"Bearer {ID}"


def test_a_silly_size_is_held_to_the_allowed_range():
    local = {"sat_display": json.dumps({"font_scale": 900})}
    assert run(display_prefs.display_script(), local=local, apply=False)["size"] == "200%"


def test_a_failing_gateway_keeps_what_the_phone_had():
    local = {"satsandesh_my_id": ID, "sat_display": json.dumps({"font_scale": 130})}
    out = run(
        display_prefs.display_script(), [{"status": 500, "body": {}}], local=local, apply=False
    )
    assert out["size"] == "130%"


# --- wiring ------------------------------------------------------------------------------------
def test_the_page_is_registered_linked_and_the_buttons_are_big():
    app_py = (Path(__file__).parent.parent / "elder_app" / "elder_app.py").read_text("utf-8")
    assert "app.add_page(settings_page.page, route=settings_page.ROUTE" in app_py
    assert "rx.script(display_script())" in app_py
    assert "href=settings_page.ROUTE" in app_py
    assert int(settings.BUTTON_MIN_HEIGHT.removesuffix("px")) >= 64
    assert settings.page() is not None


# --- the phone's own preferences (review of #237) ------------------------------------------------
PHONE = {"lang": "hi", "tts": True, "autoplay": False, "ui": "hi", "locked": True}


def _phone(out) -> dict:
    return json.loads(out["local"]["sat_prefs"])


def _with_phone():
    return {"satsandesh_my_id": ID, "sat_prefs": json.dumps(PHONE)}


def test_auto_play_is_written_to_the_phone_and_the_language_lock_is_kept():
    out = run(settings.prefs_js({"autoplay": True}), local=_with_phone())

    assert _phone(out) == {**PHONE, "autoplay": True} and out["calls"] == []


def test_read_aloud_reaches_the_phone_as_well_as_the_server():
    reply = {"status": 200, "body": {**SETTINGS, "tts_on": False}}
    out = run(settings.save_js({"tts_on": False}), [reply], local=_with_phone())

    assert _phone(out) == {**PHONE, "tts": False}


def test_other_changes_leave_the_phones_preferences_alone():
    out = run(
        settings.save_js({"font_scale": 160}),
        [{"status": 200, "body": SETTINGS}],
        local=_with_phone(),
    )

    assert _phone(out) == PHONE


def test_loading_brings_the_phones_preferences_with_it():
    out = run(settings.load_js(), [{"status": 200, "body": SETTINGS}], local=_with_phone())

    assert json.loads(out["result"])["phone"] == PHONE


def test_the_language_fixed_on_the_phone_wins_and_auto_play_is_shown():
    state = _state()
    state.on_loaded(json.dumps({**SETTINGS, "phone": {**PHONE, "autoplay": True}}))

    assert (state.lang, state.language_name, state.autoplay) == ("hi", "हिन्दी", True)


def test_the_page_offers_no_way_to_change_the_language():
    assert not hasattr(settings.SettingsState, "pick_language")
    source = Path(settings.__file__).read_text("utf-8")
    assert '{"preferred_language"' not in source  # no save sends one

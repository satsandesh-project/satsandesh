"""/agree (the first-run screen) and /mydata: the browser scripts run for real under Node, and the
pages' state is driven the way the buttons drive it."""

import ast
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from elder_app import elder_app as main
from elder_app.pages import consent, mydata, settings

ID = "11111111-2222-4333-8444-555555555555"

CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "chat"


def contract_text(file: str, name: str) -> str:
    """A string constant of the shared contract, read from its file and not imported: this app
    does not import contracts.chat, and its tests run without pydantic installed."""
    for node in ast.parse((CONTRACT / file).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} is not in contracts/chat/{file}")


HARNESS = """
const vm = require("vm");
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const local = Object.assign({}, input.local), calls = [], played = [], saved = [];
const replies = input.replies.slice();
const ctx = {
  localStorage: {
    getItem: (k) => (k in local ? local[k] : null),
    setItem: (k, v) => { local[k] = String(v); },
    removeItem: (k) => { delete local[k]; },
  },
  document: {
    body: { appendChild: () => {} },
    createElement: () => ({ click() { saved.push({ href: this.href, name: this.download }); },
                            remove() {} }),
  },
  URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => {} },
  Audio: function (url) {
    this.url = url; this.addEventListener = () => {};
    this.pause = () => played.push("pause");
    this.play = async () => { played.push(url); };
  },
  fetch: async (url, opts) => {
    opts = opts || {};
    calls.push({ url, method: opts.method || "GET", auth: (opts.headers || {}).Authorization,
                 body: opts.body ? JSON.parse(opts.body) : null });
    const r = replies.shift() || { status: 200, body: {} };
    if (r.status === 0) throw new Error("network down");
    return { ok: r.status >= 200 && r.status < 300, status: r.status,
             json: async () => r.body, blob: async () => ({}) };
  },
  setTimeout, JSON, Math, Number, Promise, Error, encodeURIComponent,
};
ctx.window = ctx;
vm.createContext(ctx);
(async () => {
  const result = await vm.runInContext(input.script, ctx);
  await new Promise((r) => setTimeout(r, 20));
  process.stdout.write(JSON.stringify({ result, local, calls, played, saved }));
})();
"""


def run(script, replies=(), local=None):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the browser-script tests did NOT run")
    payload = {
        "script": script,
        "replies": list(replies),
        "local": {"satsandesh_my_id": ID} if local is None else local,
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


def ok(body=None, status=200):
    return {"status": status, "body": body or {}}


WORDING = {
    "version": "2026-12-1",
    "language": "te",
    "text": "[te] words",
    "audio_url": "/consent/audio/te",
    "degraded": False,
    "in_your_language": True,
}
PREFS_TE = json.dumps({"lang": "te", "locked": True})


# --- the words ---------------------------------------------------------------------------------


@pytest.mark.parametrize("module", [consent, mydata])
def test_every_word_is_in_all_three_languages(module):
    for key, texts in module.WORDS.items():
        assert len(texts) == 3 and all(t.strip() for t in texts), key
    assert module.words_for("te")["title"] != module.words_for("en")["title"]
    assert module.words_for("xx") == module.words_for("en")


def test_settings_links_to_my_data_in_all_languages():
    for lang in ("te", "hi", "en"):
        assert settings.words_for(lang)["my_data"]
    assert mydata.ROUTE in str(settings.page().render())


def test_the_page_and_screen_are_registered_and_the_menu_words_unchanged():
    assert {consent.ROUTE, mydata.ROUTE} <= {"/agree", "/mydata"}
    assert main.consent_page is consent and main.mydata_page is mydata


# --- the gate on the main page -----------------------------------------------------------------


def test_the_gate_sends_someone_who_has_not_agreed_to_the_consent_screen():
    out = run(consent.check_js(), [ok({"accepted": False})])
    assert out["result"] == "needed"
    assert out["calls"][0]["url"].endswith("/me/consent")
    assert out["calls"][0]["auth"] == f"Bearer {ID}"
    state = main.State(_reflex_internal_init=True)
    assert state.on_consent_checked("needed") is not None
    assert state.on_consent_checked("yes") is None and state.on_consent_checked("") is None


@pytest.mark.parametrize(
    "reply", [ok({"accepted": True}), {"status": 500, "body": {}}, {"status": 0, "body": {}}]
)
def test_the_gate_never_blocks_when_agreed_or_when_it_cannot_ask(reply):
    assert run(consent.check_js(), [reply])["result"] != "needed"
    assert run(consent.check_js(), [], local={})["result"] == ""


def test_a_new_person_and_a_returning_one_are_both_checked():
    state = main.State(_reflex_internal_init=True)
    state.display_name_input = "Lakshmi"
    assert len(state.join_circle()) == 4
    assert len(main.State(_reflex_internal_init=True).on_name_loaded("Lakshmi")) == 2


# --- the consent screen's scripts --------------------------------------------------------------


def test_the_screen_reads_the_phones_language_and_asks_for_that_wording():
    out = run(
        consent.load_js(),
        [ok({"accepted": False}), ok(WORDING)],
        local={"satsandesh_my_id": ID, "sat_prefs": PREFS_TE},
    )
    wording = json.loads(out["result"])
    assert wording == {
        "version": "2026-12-1",
        "language": "te",
        "text": "[te] words",
        "audio": "/consent/audio/te",
        "degraded": False,
    }
    assert out["calls"][1]["url"].endswith("/consent?language=te")


def test_a_language_the_phone_does_not_know_falls_back_to_english():
    out = run(
        consent.load_js(),
        [ok({"accepted": False}), ok(WORDING)],
        local={"satsandesh_my_id": ID, "sat_prefs": json.dumps({"lang": "xx"})},
    )
    assert out["calls"][1]["url"].endswith("/consent?language=en")


def test_someone_who_already_agreed_just_goes_home():
    assert run(consent.load_js(), [ok({"accepted": True})])["result"] == "yes"
    state = main_consent_state()
    assert state.on_loaded("yes") is not None


def test_signed_out_or_refused_or_down_each_say_so():
    assert run(consent.load_js(), [], local={})["result"] == "signin"
    assert run(consent.load_js(), [{"status": 401, "body": {}}])["result"] == "signin"
    assert run(consent.load_js(), [{"status": 500, "body": {}}])["result"] == ""
    assert run(consent.load_js(), [{"status": 0, "body": {}}])["result"] == ""


def test_the_voice_is_fetched_only_when_listen_is_pressed_and_plays():
    loading = run(consent.load_js(), [ok({"accepted": False}), ok(WORDING)])
    assert not any("/audio/" in c["url"] for c in loading["calls"])  # nothing downloaded yet
    out = run(consent.play_js("/consent/audio/te"), [ok()])
    assert out["result"] == "ok" and out["played"] == ["blob:x"]
    assert out["calls"][0]["url"].endswith("/consent/audio/te")
    assert out["calls"][0]["auth"] == f"Bearer {ID}"


def test_a_voice_that_will_not_load_says_so_and_does_not_throw():
    assert (
        run(consent.play_js("/consent/audio/te"), [{"status": 404, "body": {}}])["result"]
        == "error"
    )
    assert (
        run(consent.play_js("/consent/audio/te"), [{"status": 0, "body": {}}])["result"] == "error"
    )


def test_agreeing_names_the_version_and_language_it_was_shown_in():
    out = run(consent.accept_js("2026-12-1", "te"), [ok({}, 201)])
    assert out["result"] == "ok"
    call = out["calls"][0]
    assert call["method"] == "POST" and call["url"].endswith("/me/consent")
    assert call["body"] == {"version": "2026-12-1", "language": "te"}


def test_agreeing_to_old_wording_is_stale_not_a_success():
    assert run(consent.accept_js("old", "te"), [{"status": 409, "body": {}}])["result"] == "stale"
    assert run(consent.accept_js("v", "te"), [{"status": 500, "body": {}}])["result"] == "error"


# --- the consent screen's state ----------------------------------------------------------------


def main_consent_state():
    return consent.ConsentState(_reflex_internal_init=True)


def test_the_screen_shows_the_wording_and_nothing_is_agreed_by_opening_it():
    state = main_consent_state()
    state.on_loaded(
        json.dumps(
            {
                "version": "v1",
                "language": "te",
                "text": "words",
                "audio": "/consent/audio/te",
                "degraded": False,
            }
        )
    )
    assert state.status == "ready" and state.text == "words" and state.has_voice
    text = str(consent.page().render())
    assert "data-consent-text" in text and "listen" in text and "agree" in text
    assert "checkbox" not in text and "checked" not in text  # nothing pre-ticked


def test_no_voice_means_no_listen_button_and_a_plain_note():
    state = main_consent_state()
    state.on_loaded(
        json.dumps(
            {
                "version": "v1",
                "language": "te",
                "text": "spare words",
                "audio": "",
                "degraded": True,
            }
        )
    )
    assert not state.has_voice
    assert state.listen() is None and state.status == "audio_error"


def test_agreeing_goes_home_and_a_failure_stays_so_it_can_be_tried_again():
    state = main_consent_state()
    state.on_loaded(
        json.dumps(
            {
                "version": "v1",
                "language": "hi",
                "text": "t",
                "audio": "/consent/audio/te",
                "degraded": False,
            }
        )
    )
    assert state.agree() is not None and state.status == "saving"
    assert state.agree() is None  # a double tap does not send twice
    state.on_agreed("error")
    assert state.status == "save_error"
    assert state.on_agreed("ok") is not None  # the redirect home


def test_a_stale_version_reloads_the_wording_instead_of_agreeing_to_it():
    state = main_consent_state()
    state.version = "v1"
    state.on_loaded(
        json.dumps(
            {
                "version": "v1",
                "language": "te",
                "text": "t",
                "audio": "/consent/audio/te",
                "degraded": False,
            }
        )
    )
    state.agree()
    assert state.on_agreed("stale") is not None and state.status == "loading"


def test_the_screens_own_words_follow_the_phones_language():
    state = main_consent_state()
    state.on_lang("hi")
    assert state.t["agree"] == "सहमत हूँ"
    state.on_lang("zz")
    assert state.t["agree"] == "Agree"


# --- my data: the scripts ----------------------------------------------------------------------


def test_the_page_reads_a_waiting_request():
    out = run(mydata.load_js(), [ok({"status": "pending", "id": "x"})])
    assert json.loads(out["result"])["status"] == "pending"


def test_no_request_yet_is_none():
    out = run(mydata.load_js(), [{"status": 404, "body": {}}])
    assert json.loads(out["result"]) == {"status": "none"}


def refused(status, detail):
    return {"status": status, "body": {"detail": detail}}


def test_only_the_gateways_own_words_mean_the_data_was_removed():
    out = run(mydata.load_js(), [refused(401, mydata.ACCOUNT_REMOVED_DETAIL)])
    assert out["result"] == "removed"


@pytest.mark.parametrize(
    "reply",
    [
        {"status": 401, "body": {}},
        refused(401, "Invalid token"),
        refused(401, "Not authenticated"),
        {"status": 403, "body": {}},
        refused(403, "Forbidden by the proxy"),
        refused(403, mydata.ACCOUNT_REMOVED_DETAIL),
    ],
)
def test_any_other_refusal_is_just_please_sign_in_and_forgets_nothing(reply):
    out = run(mydata.load_js(), [reply])
    assert out["result"] == "signin"
    assert out["local"]["satsandesh_my_id"] == ID


def test_a_sign_in_that_may_not_ask_yet_is_said_plainly():
    out = run(mydata.load_js(), [refused(403, mydata.NEEDS_SIGN_IN_DETAIL)])
    assert out["result"] == "later" and out["local"]["satsandesh_my_id"] == ID


def test_the_page_uses_the_gateways_words():
    for name in ("ACCOUNT_REMOVED_DETAIL", "NEEDS_SIGN_IN_DETAIL"):
        assert getattr(mydata, name) == contract_text("mydata.py", name)


def test_a_declined_request_is_read_with_its_note():
    out = run(mydata.load_js(), [ok({"status": "declined", "decision_note": "Call us"})])
    assert json.loads(out["result"])["decision_note"] == "Call us"


def test_asking_sends_the_reason_trimmed_or_null():
    out = run(mydata.ask_js("  moving away "), [ok({"status": "pending"}, 201)])
    assert out["calls"][0]["body"] == {"reason": "moving away"}
    assert run(mydata.ask_js("   "), [ok({"status": "pending"}, 201)])["calls"][0]["body"] == {
        "reason": None
    }


def test_asking_when_one_is_already_waiting_shows_that_one():
    out = run(mydata.ask_js(""), [{"status": 409, "body": {}}, ok({"status": "pending"})])
    assert json.loads(out["result"])["status"] == "pending"


def test_withdrawing_deletes_the_request():
    out = run(mydata.withdraw_js(), [ok({"status": "withdrawn"})])
    assert out["calls"][0]["method"] == "DELETE"
    assert json.loads(out["result"])["status"] == "withdrawn"
    assert run(mydata.withdraw_js(), [{"status": 409, "body": {}}])["result"] == "error"


def test_the_download_saves_a_file_named_for_the_person_to_find():
    out = run(mydata.export_js(), [ok({"profile": {}})])
    assert out["result"] == "ok" and out["saved"][0]["name"] == "satsandesh-my-data.zip"
    assert out["calls"][0]["url"].endswith("/me/export/archive")
    assert run(mydata.export_js(), [{"status": 500, "body": {}}])["result"] == "error"


def test_forgetting_clears_this_phones_identity_and_keeps_display_settings():
    keep = {"sat_prefs": PREFS_TE}
    start = {
        "satsandesh_my_id": ID,
        "satsandesh_my_name": "Lakshmi",
        "satsandesh_contacts": "[]",
        "satsandesh_tour_done": "1",
        **keep,
    }
    out = run(mydata.forget_js(), [], local=start)
    assert out["local"] == keep


# --- my data: the state ------------------------------------------------------------------------


def my_state():
    return mydata.MyDataState(_reflex_internal_init=True)


def test_asking_takes_two_presses_and_a_stray_send_does_nothing():
    state = my_state()
    assert state.send_request() is None and state.status == ""  # the question was never opened
    state.open_confirm()
    assert state.confirming
    assert state.send_request() is not None and state.status == "working"
    state.on_asked(json.dumps({"status": "pending"}))
    assert state.request == "pending" and not state.confirming and state.status == "asked"


def test_saying_no_closes_the_question_and_sends_nothing():
    state = my_state()
    state.open_confirm()
    state.close_confirm()
    assert not state.confirming and state.send_request() is None


def test_a_failed_ask_says_so_and_the_request_stays_unsent():
    state = my_state()
    state.open_confirm()
    state.send_request()
    state.on_asked("error")
    assert state.status == "error" and state.request == "none"


def test_a_waiting_request_cannot_be_asked_again_but_can_be_taken_back():
    state = my_state()
    state.request = "pending"
    state.confirming = True
    assert state.send_request() is None
    assert state.withdraw() is not None
    state.on_withdrawn(json.dumps({"status": "withdrawn"}))
    assert state.request == "withdrawn" and state.can_ask


def test_a_declined_person_reads_the_note_and_may_ask_again():
    state = my_state()
    state.on_loaded(json.dumps({"status": "declined", "decision_note": "Call the office"}))
    assert state.decision_note == "Call the office" and state.can_ask
    assert "data-decision-note" in str(mydata.page().render())


def test_removed_clears_the_phone_and_hides_the_rest_of_the_page():
    state = my_state()
    assert state.on_loaded("removed") is not None and state.request == "removed"
    assert not state.can_ask


def test_a_page_with_no_sign_in_or_no_answer_says_so():
    state = my_state()
    state.on_loaded("signin")
    assert state.status == "signin"
    state.on_loaded("")
    assert state.status == "error"


def test_a_sign_in_that_may_not_ask_is_offered_neither_thing():
    state = my_state()
    assert not state.loaded  # and the page offers nothing until it has asked
    assert state.on_loaded("later") is None
    assert state.loaded and state.not_open and state.status == ""
    assert state.request != "removed"
    state.on_loaded(json.dumps({"status": "none"}))  # once the sign-in is good enough
    assert not state.not_open
    text = str(mydata.page().render())
    assert "later_title" in text and "not_open" in text


def test_the_two_questions_are_on_the_page_and_the_erase_button_only_opens_the_question():
    import re

    text = str(mydata.page().render())
    assert "start_export" in text and "open_confirm" in text
    events = set(re.findall(r"my_data_state\.(\w+?)(?:_rx_state_)?\b", text))
    assert "send_request" in events  # the second press exists...
    first = str(mydata._button("x", mydata.MyDataState.open_confirm).render())
    assert "send_request" not in first  # ...and is not what the first button does


def test_the_button_is_called_what_the_wording_tells_the_person_to_press():
    wording = contract_text("consent.py", "CONSENT_TEXT_EN")
    assert f"press {consent.WORDS['agree'][2]}" in wording


def test_listen_fetches_the_path_the_gateway_gave_not_one_made_up_here():
    state = main_consent_state()
    state.on_loaded(
        json.dumps(
            {
                "version": "v",
                "language": "te",
                "text": "t",
                "audio": "/media/abc",
                "degraded": False,
            }
        )
    )
    assert "/media/abc" in str(state.listen())
    assert "/consent/audio" not in consent.play_js("/media/abc")


# --- behind the web server (infra/caddy/Caddyfile) ---------------------------------------------

_CADDYFILE = Path(__file__).resolve().parents[3] / "infra" / "caddy" / "Caddyfile"


def _goes_to_the_gateway(path: str) -> bool:
    patterns = re.findall(r"^\s*handle\s+(/\S*)\s*\{", _CADDYFILE.read_text(encoding="utf-8"), re.M)
    return any(
        path.startswith(p[:-1]) if p.endswith("*") else path == p
        for p in patterns
        if p not in ("/*", "/")
    )


@pytest.mark.parametrize(
    "path",
    [
        "/consent",
        "/consent/audio/te",
        "/me/consent",
        "/me/erasure-request",
        "/me/export/archive",
    ],
)
def test_the_web_server_sends_what_these_screens_call_to_the_gateway(path):
    assert _goes_to_the_gateway(path), f"{path} would get the app's own 404 page"


def test_these_screens_are_not_on_addresses_the_gateway_takes():
    for page in (consent, mydata):
        assert not _goes_to_the_gateway(page.ROUTE), page.ROUTE

"""The voice-command button on every page: the browser script runs for real under Node."""

import base64
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from elder_app import voice_command

HARNESS = Path(__file__).with_name("voice_widget_harness.js")
ID = "11111111-2222-4333-8444-555555555555"
CONTACTS = [{"id": "c-lakshmi", "name": "Lakshmi"}, {"id": "c-raju", "name": "Raju"}]
LOCAL = {
    "satsandesh_my_id": ID,
    "sat_prefs": json.dumps({"lang": "te", "locked": True}),
    "satsandesh_contacts": json.dumps(CONTACTS),
}
CONFIRM = {
    "status": "confirm",
    "language": "te",
    "spoken_text": "Send a message to Lakshmi?",
    "target": {"contact_id": "c-lakshmi", "name": "Lakshmi"},
    "confirm_token": "confirm-token-aaaaaaaaaaaa",
}
READY = {
    "status": "ready",
    "language": "te",
    "spoken_text": "Now say your message for Lakshmi.",
    "target": {"contact_id": "c-lakshmi", "name": "Lakshmi"},
}
UPLOADED = {"uri": "media:m1", "format": "wav_pcm16", "duration_ms": 2000}
ACK = {"id": "m-1", "status": "sent"}

# Press the round button, let 400 ms pass, speak for a second and let go.
ASK = """
  h.ctx.satVoiceUi.press(); h.fire(400); await h.tick();
  h.feed(1.0); h.advance(1000); h.ctx.satVoiceUi.release(); await h.tick();
"""


def run(scenario, replies=(), local=None, **extra):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed: the browser-script tests did NOT run")
    payload = {
        "script": voice_command.voice_script(),
        "scenario": scenario,
        "replies": [
            {"status": 200, "body": r}
            if not isinstance(r, tuple)
            else {"status": r[0], "body": r[1]}
            for r in replies
        ],
        "local": LOCAL if local is None else local,
        **extra,
    }
    proc = subprocess.run(
        [node, str(HARNESS)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


# --- asking ------------------------------------------------------------------------------------
def test_holding_and_speaking_sends_the_recording_and_the_phones_contacts():
    out = run(ASK + "return h.panel().textContent;", [CONFIRM])
    call = out["calls"][0]

    assert call["url"].endswith("/voice-command") and call["auth"] == f"Bearer {ID}"
    assert call["json"]["format"] == "wav_pcm16" and call["json"]["language"] == "te"
    assert call["json"]["contacts"] == CONTACTS
    wav = base64.b64decode(call["json"]["audio_b64"])
    assert wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
    assert int.from_bytes(wav[24:28], "little") == 16000  # 16 kHz, whatever the microphone ran at


def test_the_sentence_is_shown_and_read_aloud_with_one_big_yes():
    out = run(ASK + "return [h.panel().textContent, h.buttons()];", [CONFIRM])

    shown, buttons = out["result"]
    assert "Send a message to Lakshmi?" in shown
    assert buttons == ["అవును", "కాదు"]
    assert out["spoken"][-1] == ["Send a message to Lakshmi?", "te-IN"]


def test_nothing_is_sent_to_anyone_before_yes():
    out = run(ASK + "return 1;", [CONFIRM])

    assert [c["url"].rsplit("/", 1)[-1] for c in out["calls"]] == ["voice-command"]


def test_a_quick_tap_only_gives_a_hint_and_asks_nothing():
    out = run(
        "h.ctx.satVoiceUi.press(); h.ctx.satVoiceUi.release(); await h.tick();"
        " return h.panel().textContent;"
    )

    assert "నొక్కి ఉంచి" in out["result"] and out["calls"] == []


def test_a_recording_that_is_too_short_asks_nothing():
    out = run(
        "h.ctx.satVoiceUi.press(); h.fire(400); await h.tick(); h.feed(0.1); h.advance(100);"
        " h.ctx.satVoiceUi.release(); await h.tick(); return h.panel().textContent;"
    )

    assert out["calls"] == [] and "నొక్కి ఉంచి" in out["result"]


def test_a_person_who_is_not_signed_in_gets_no_button_and_no_action():
    out = run(
        "h.ctx.satVoiceUi.press(); h.fire(400); await h.tick();"
        " return [h.ctx.satVoiceUi.ui.root.style.display, h.timers.length];",
        local={},
    )

    assert out["result"] == ["none", 0] and out["calls"] == []


def test_the_sign_in_page_has_no_button():
    out = run("return h.ctx.satVoiceUi.ui.root.style.display;", path="/claim")

    assert out["result"] == "none"


def test_the_button_is_large_and_has_a_spoken_name():
    out = run(
        "const b = h.launcher();"
        " return [b.style.width, b.style.height, b.getAttribute('aria-label')];"
    )

    assert out["result"] == ["96px", "96px", voice_command.TEXTS["te"]["mic_label"]]


# --- the answers --------------------------------------------------------------------------------
def test_two_of_a_name_show_a_button_for_each_and_choosing_leads_to_a_confirmation():
    choose = {
        "status": "choose",
        "language": "te",
        "spoken_text": "Which one? Lakshmi Devi, Lakshmi Rao",
        "choices": [
            {"contact_id": "a", "name": "Lakshmi Devi", "choose_token": "choose-a-aaaaaaaaaaaaaaa"},
            {"contact_id": "b", "name": "Lakshmi Rao", "choose_token": "choose-b-bbbbbbbbbbbbbbb"},
        ],
    }
    out = run(
        ASK + "const names = h.buttons(); h.button('Lakshmi Rao').fire('click'); await h.tick();"
        " return [names, h.panel().textContent];",
        [choose, CONFIRM],
    )

    names, shown = out["result"]
    assert names[:2] == ["Lakshmi Devi", "Lakshmi Rao"]
    assert out["calls"][1]["url"].endswith("/voice-command/choose")
    assert out["calls"][1]["json"] == {"choose_token": "choose-b-bbbbbbbbbbbbbbb"}
    assert "Send a message to Lakshmi?" in shown


@pytest.mark.parametrize("status", ["no_match", "not_understood", "try_again"])
def test_a_gentle_answer_is_read_aloud_and_offers_no_yes(status):
    reply = {"status": status, "language": "te", "spoken_text": "Please say it again."}
    out = run(ASK + "return h.buttons();", [reply])

    assert out["result"] == ["మూసివేయి"] and out["spoken"][-1][0] == "Please say it again."


def test_the_server_being_unreachable_is_said_aloud():
    out = run(ASK + "return h.panel().textContent;", [(0, {})])

    assert voice_command.TEXTS["te"]["network"] in out["result"]
    assert voice_command.TEXTS["te"]["network"] in out["spoken"][-1][0]


def test_asking_too_often_says_to_wait():
    out = run(ASK + "return h.panel().textContent;", [(429, {})])

    assert voice_command.TEXTS["te"]["wait"] in out["result"]


def test_a_refused_microphone_is_said_and_nothing_is_sent():
    out = run(
        "h.ctx.satVoiceUi.press(); h.fire(400); await h.tick(); return h.panel().textContent;",
        micDenied=True,
    )

    assert voice_command.TEXTS["te"]["no_mic"] in out["result"] and out["calls"] == []


# --- after yes -----------------------------------------------------------------------------------
YES_THEN_SPEAK = (
    ASK
    + """
  h.button('అవును').fire('click'); await h.tick();
  const hold = h.button('నొక్కి ఉంచి మీ సందేశం');
  hold.fire('pointerdown'); await h.tick(); h.feed(2.0); h.advance(2000);
  hold.fire('pointerup'); await h.tick();
  return h.panel().textContent;
"""
)


def test_after_yes_the_message_is_recorded_uploaded_and_sent_to_that_person():
    out = run(YES_THEN_SPEAK, [CONFIRM, READY, UPLOADED, ACK])

    urls = [c["url"].rsplit("/", 1)[-1] for c in out["calls"]]
    assert urls[:2] == ["voice-command", "confirm"] and urls[3] == "messages"
    assert out["calls"][1]["json"] == {"confirm_token": CONFIRM["confirm_token"]}
    upload, message = out["calls"][2], out["calls"][3]
    assert "/media?format=wav_pcm16&duration_ms=" in upload["url"] and upload["type"] == "audio/wav"
    assert message["json"]["target_id"] == "c-lakshmi" and message["json"]["target_type"] == "user"
    assert message["json"]["kind"] == "voice" and message["json"]["media_ref"]["uri"] == "media:m1"
    assert message["json"]["source_lang"] == "te"
    assert "Lakshmi" in out["result"]


def test_the_message_is_not_sent_until_the_button_is_let_go():
    out = run(
        ASK
        + """
  h.button('అవును').fire('click'); await h.tick();
  const hold = h.button('నొక్కి ఉంచి మీ సందేశం');
  hold.fire('pointerdown'); await h.tick(); h.feed(2.0);
  return 1;
""",
        [CONFIRM, READY],
    )

    assert [c["url"].rsplit("/", 1)[-1] for c in out["calls"]] == ["voice-command", "confirm"]


def test_saying_no_closes_everything_and_sends_nothing():
    out = run(
        ASK + "h.button('కాదు').fire('click'); await h.tick(); return h.panel().style.display;",
        [CONFIRM],
    )

    assert out["result"] == "none" and len(out["calls"]) == 1


def test_a_confirmation_that_has_expired_says_so():
    out = run(
        ASK + "h.button('అవును').fire('click'); await h.tick(); return h.panel().textContent;",
        [CONFIRM, (410, {})],
    )

    assert voice_command.TEXTS["te"]["expired"] in out["result"]


def test_a_message_that_fails_to_send_says_so_and_does_not_claim_it_was_sent():
    out = run(YES_THEN_SPEAK, [CONFIRM, READY, UPLOADED, (500, {})])

    assert voice_command.TEXTS["te"]["failed_send"] in out["result"]
    assert "Lakshmi." not in out["result"]


# --- groups ---------------------------------------------------------------------------------------
GROUPS = [
    {"id": "g-family", "name": "Family", "kind": "group"},
    {"id": "g-news", "name": "News", "kind": "announcement"},
]
FAMILY = {"contact_id": "circle:g-family", "name": "Family"}


def test_the_persons_groups_are_offered_with_their_contacts_but_not_announcements():
    out = run(ASK + "return 1;", [CONFIRM], groups=GROUPS)

    assert out["calls"][0]["json"]["contacts"] == [
        *CONTACTS,
        {"id": "circle:g-family", "name": "Family"},
    ]
    assert [c["auth"] for c in out["groupCalls"]] == [f"Bearer {ID}"]


def test_groups_that_cannot_be_read_leave_the_people():
    out = run(ASK + "return h.buttons();", [CONFIRM], groups="down")

    assert out["calls"][0]["json"]["contacts"] == CONTACTS
    assert out["result"] == ["అవును", "కాదు"]


def test_the_list_never_passes_the_contracts_limit():
    many = [{"id": f"c-{i}", "name": f"Person {i}"} for i in range(250)]
    local = {**LOCAL, "satsandesh_contacts": json.dumps(many)}
    out = run(ASK + "return 1;", [CONFIRM], local=local, groups=GROUPS)

    sent = out["calls"][0]["json"]["contacts"]
    assert len(sent) == 200 and sent[-1]["id"] == "circle:g-family"


def test_a_message_for_a_group_says_so_before_yes_and_is_sent_to_the_group():
    confirm = {**CONFIRM, "spoken_text": "Send a message to Family?", "target": FAMILY}
    asked = run(ASK + "return h.panel().textContent;", [confirm], groups=GROUPS)
    out = run(YES_THEN_SPEAK, [confirm, {**READY, "target": FAMILY}, UPLOADED, ACK], groups=GROUPS)

    warning = voice_command.TEXTS["te"]["to_group"]
    assert warning in asked["result"] and warning in asked["spoken"][-1][0]
    message = out["calls"][3]["json"]
    assert (message["target_type"], message["target_id"]) == ("circle", "g-family")


def test_a_person_and_a_group_of_one_name_can_be_told_apart():
    choose = {
        "status": "choose",
        "language": "te",
        "spoken_text": "Which one?",
        "choices": [
            {"contact_id": "a", "name": "Family", "choose_token": "choose-a-aaaaaaaaaaaaaaa"},
            {**FAMILY, "choose_token": "choose-b-bbbbbbbbbbbbbbb"},
        ],
    }
    out = run(ASK + "return h.buttons();", [choose], groups=GROUPS)

    assert out["result"][:2] == ["Family", f"Family ({voice_command.TEXTS['te']['group']})"]


# --- the words and the file -----------------------------------------------------------------------
def test_every_language_has_every_word():
    english = set(voice_command.TEXTS["en"])
    for lang in ("hi", "te"):
        assert set(voice_command.TEXTS[lang]) == english, lang
        assert all(text.strip() for text in voice_command.TEXTS[lang].values())


def test_telugu_and_hindi_words_are_in_their_own_scripts():
    assert all(re.search(r"[\u0C00-\u0C7F]", t) for t in voice_command.TEXTS["te"].values())
    assert all(re.search(r"[\u0900-\u097F]", t) for t in voice_command.TEXTS["hi"].values())


def test_the_script_has_no_placeholder_left_and_is_loaded_in_the_page_head():
    script = voice_command.voice_script()
    assert "__GATEWAY__" not in script and "__TEXTS__" not in script
    app_py = (Path(__file__).parent.parent / "elder_app" / "elder_app.py").read_text("utf-8")
    assert "rx.script(voice_script())" in app_py


def test_the_wav_header_and_downsampling_are_right():
    out = run(
        "const w = h.ctx.satVoice.encodeWav(new h.ctx.Float32Array([0, 0.5, -0.5, 1]), 16000);"
        " return [Array.from(w.slice(0, 4)), w.length, h.ctx.satVoice.downsample("
        "new h.ctx.Float32Array(48), 48000, 16000).length];"
    )

    header, length, down = out["result"]
    assert bytes(header) == b"RIFF" and length == 44 + 8 and down == 16


# --- the microphone is never left on (review of #240) --------------------------------------------
def test_a_finger_lifted_before_permission_is_given_leaves_the_microphone_off():
    out = run(
        "h.ctx.satVoiceUi.press(); h.fire(400); await h.tick(); h.ctx.satVoiceUi.release();"
        " await h.tick(); h.grant(); await h.tick();"
        " return [h.stopped(), h.ctx.satVoiceUi.ui.mode, h.timers.length];",
        slowMic=True,
    )

    assert out["result"] == [1, "idle", 0] and out["calls"] == []


def test_the_message_button_let_go_before_permission_leaves_the_microphone_off():
    out = run(
        ASK.replace(
            "h.fire(400); await h.tick();",
            "h.fire(400); await h.tick(); h.grant(); await h.tick();",
        )
        + """
  h.button('అవును').fire('click'); await h.tick();
  const hold = h.button('నొక్కి ఉంచి మీ సందేశం');
  const before = h.stopped();
  hold.fire('pointerdown'); await h.tick(); hold.fire('pointerup'); await h.tick();
  h.grant(); await h.tick();
  return [h.stopped() - before, h.ctx.satVoiceUi.ui.mode];
""",
        [CONFIRM, READY],
        slowMic=True,
    )

    assert out["result"] == [1, "await-message"]
    assert [c["url"].rsplit("/", 1)[-1] for c in out["calls"]] == ["voice-command", "confirm"]


def test_pressing_no_while_recording_a_message_switches_the_microphone_off():
    out = run(
        ASK
        + """
  h.button('అవును').fire('click'); await h.tick();
  const hold = h.button('నొక్కి ఉంచి మీ సందేశం');
  const before = h.stopped();
  hold.fire('pointerdown'); await h.tick(); h.feed(1.0);
  h.button('కాదు').fire('click'); await h.tick();
  return [h.stopped() - before, h.timers.length];
""",
        [CONFIRM, READY],
    )

    assert out["result"] == [1, 0]

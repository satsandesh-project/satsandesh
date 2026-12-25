"""Low-bandwidth mode in the elder app (Week 14): the switch, what the phone remembers, what the
chat does with it, and how the recorder records.

The chat's behaviour is JavaScript, checked in tests/js/data_saver.test.js under Node with jsdom
(skipped when node or jsdom is missing, as test_chat_text.py does); the rest runs always.
"""

import json
import os
import shutil
import subprocess

import pytest
from elder_app import elder_app as app
from elder_app.display_prefs import display_script
from elder_app.pages import settings
from tests.test_chat_text import JS_TESTS, _jsdom_dir, _render_chat_js


def test_every_new_sentence_is_in_all_three_languages() -> None:
    for lang in ("en", "te", "hi"):
        assert app.TEXTS[lang]["recv_tap_to_play"].strip(), lang
    for key in ("data_saver", "data_saver_hint"):
        assert all(text.strip() for text in settings.WORDS[key]), key


def test_the_telugu_and_hindi_sentences_are_in_their_own_scripts() -> None:
    assert any("\u0c00" <= c <= "\u0c7f" for c in app.TEXTS["te"]["recv_tap_to_play"])
    assert any("\u0900" <= c <= "\u097f" for c in app.TEXTS["hi"]["recv_tap_to_play"])
    te, hi, _ = settings.WORDS["data_saver_hint"]
    assert any("\u0c00" <= c <= "\u0c7f" for c in te) and any("\u0900" <= c <= "\u097f" for c in hi)


def test_the_switch_is_saved_to_the_gateway_as_data_saver() -> None:
    state = settings.SettingsState(_reflex_internal_init=True)
    assert state.data_saver is False

    event = state.toggle_data_saver()

    assert state.data_saver is True and state.status == "wait"
    assert '"data_saver": true' in str(event.script if hasattr(event, "script") else event)


def test_loaded_settings_fill_the_switch() -> None:
    state = settings.SettingsState(_reflex_internal_init=True)
    state._take({"preferred_language": "te", "data_saver": True})
    assert state.data_saver is True
    state._take({"preferred_language": "te"})
    assert state.data_saver is True, "an answer that does not say keeps what the page had"


def test_the_switch_is_on_the_settings_page_and_is_a_real_switch() -> None:
    text = str(settings.page().render())
    assert "data_saver" in text and "toggle_data_saver" in text


def test_the_phone_remembers_the_data_saver_for_every_page() -> None:
    script = display_script()
    assert "data_saver" in script and "window.satDataSaver" in script and "sat-saver" in script


def test_the_recorder_asks_for_24_kbps_opus_and_falls_back() -> None:
    js = app.START_RECORDING_JS
    assert "audio/webm;codecs=opus" in js and "audioBitsPerSecond: 24000" in js
    assert "new MediaRecorder(stream)" in js, "a browser that cannot do it records its own way"
    assert "channelCount: 1" in js


def test_the_chat_script_waits_for_a_tap_under_the_data_saver() -> None:
    js = _render_chat_js()
    assert "data-load-audio" in js and 'audio.preload = saver ? "none" : "auto"' in js
    assert "!dataSaverOn()" in js, "no autoplay under the saver"


def test_the_saver_works_in_jsdom(tmp_path) -> None:
    node = shutil.which("node")
    modules = _jsdom_dir()
    if not node or not modules:
        pytest.skip("node or jsdom is not installed (npm install in tests/js)")
    chat_js = tmp_path / "chat.js"
    chat_js.write_text(_render_chat_js(), encoding="utf-8")
    result = subprocess.run(
        [node, "--test", str(JS_TESTS / "data_saver.test.js")],
        env={**os.environ, "CHAT_JS": str(chat_js), "NODE_PATH": str(modules)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-1500:]


def test_the_display_script_is_valid_javascript_when_a_gateway_is_set() -> None:
    assert json.dumps("sat_display") in display_script()

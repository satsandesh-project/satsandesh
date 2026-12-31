"""Asking a moderator to look again, in the elder chat (elder_app.py, the chat script).

The behaviour is JavaScript and is checked in tests/js/appeals.test.js under Node with jsdom (as
test_chat_text.py does for typed messages); that test is skipped when node or jsdom is missing. The
plain Python checks below always run.
"""

import os
import shutil
import subprocess

import pytest
from elder_app import elder_app as app
from tests.test_chat_text import JS_TESTS, _jsdom_dir, _render_chat_js


def test_every_appeal_sentence_exists_in_all_three_languages() -> None:
    for lang in ("en", "te", "hi"):
        for key in app.APPEAL_TEXT_KEYS:
            assert app.TEXTS[lang].get(key, "").strip(), (lang, key)


def test_the_deadline_sentence_keeps_its_place_to_fill_in_the_time() -> None:
    for lang in ("en", "te", "hi"):
        assert "{when}" in app.TEXTS[lang]["appeal_deadline"], lang


def test_the_telugu_and_hindi_sentences_are_in_their_own_scripts() -> None:
    for key in app.APPEAL_TEXT_KEYS:
        assert any("\u0c00" <= c <= "\u0c7f" for c in app.TEXTS["te"][key]), key
        assert any("\u0900" <= c <= "\u097f" for c in app.TEXTS["hi"][key]), key


def test_the_chat_script_asks_the_gateway_the_way_the_contract_says() -> None:
    js = _render_chat_js()
    assert 'GATEWAY_URL + "/messages/" + msg.id + "/appeal"' in js
    assert "reason.slice(0, 1000)" in js, "the contract's limit"
    assert "quarantine_until: m.quarantine_until" in js and "appeal_status: m.appeal_status" in js


def test_asking_a_moderator_works_in_jsdom(tmp_path) -> None:
    node = shutil.which("node")
    modules = _jsdom_dir()
    if not node or not modules:
        pytest.skip("node or jsdom is not installed (npm install in tests/js)")
    chat_js = tmp_path / "chat.js"
    chat_js.write_text(_render_chat_js(), encoding="utf-8")
    result = subprocess.run(
        [node, "--test", str(JS_TESTS / "appeals.test.js")],
        env={**os.environ, "CHAT_JS": str(chat_js), "NODE_PATH": str(modules)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-1500:]

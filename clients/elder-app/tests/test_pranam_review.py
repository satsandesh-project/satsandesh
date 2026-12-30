"""The pranam review page (`/pranam-review`, Week 15): the words, the page, and the script.

The behaviour is all in `assets/pranam_review.js`, checked in `tests/js/pranam_review.test.js` under
Node with jsdom against a fake gateway, `<audio>` and clock. NOT checked here: the Telugu and Hindi
wording, which no native reader has read.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from elder_app import elder_app
from elder_app.pages import pranam_review, satsang_admin
from elder_app.pages.pranam_review_texts import TEXTS

HERE = Path(__file__).resolve().parent
ASSET = HERE.parent / "assets" / "pranam_review.js"


def test_the_three_languages_say_the_same_things():
    assert set(TEXTS) == {"en", "te", "hi"}
    keys = set(TEXTS["en"])
    for lang, words in TEXTS.items():
        assert set(words) == keys, lang
        assert all(v.strip() for v in words.values()), lang
        assert "{n}" in words["seconds"], lang
    for key in keys:
        assert TEXTS["te"][key] != TEXTS["en"][key], key
        assert TEXTS["hi"][key] != TEXTS["en"][key], key


def test_every_word_the_script_asks_for_exists():
    source = ASSET.read_text(encoding="utf-8")
    asked = set(re.findall(r"\bsay\(\"([a-z_]+)\"\)", source))
    assert asked, 'the script takes its words with say("key")'
    assert asked <= set(TEXTS["en"]), asked - set(TEXTS["en"])
    for key in re.findall(r"\"((?:gone|done|reason|advice)_[a-z_]+)\"", source):
        assert key in TEXTS["en"], key


def test_one_sign_in_serves_the_satsang_admin_page_and_this_one():
    source = ASSET.read_text(encoding="utf-8")
    assert 'var TOKEN_KEY = "satsang_admin_token";' in source
    assert 'TOKEN_KEY = "satsang_admin_token"' in satsang_admin.js_sign_in()


def test_the_app_serves_the_page():
    routes = set(elder_app.app._unevaluated_pages)
    assert pranam_review.ROUTE == "/pranam-review" and "pranam-review" in routes


def test_the_elder_app_gains_only_an_import_and_one_add_page_line():
    source = Path(elder_app.__file__).read_text(encoding="utf-8")
    lines = [line for line in source.splitlines() if "pranam_review" in line]
    assert len(lines) == 2, lines
    assert lines[0] == "import elder_app.pages.pranam_review as pranam_review_pg"
    assert lines[1].startswith("app.add_page(pranam_review_pg.page,")
    assert "/pranam-review" not in source, "no way into it from the elder screens"


def test_the_token_is_never_in_reflex_state():
    source = Path(pranam_review.__file__).read_text(encoding="utf-8")
    assert "rx.State" not in source
    rendered = str(pranam_review.page())
    assert "/pranam_review.js" in rendered and "data-texts" in rendered


def test_decline_is_not_made_alarming():
    css = ASSET.read_text(encoding="utf-8").split("var CSS = [")[1].split("].join")[0]
    assert "#8A1C1C" not in css and "#6B1111" not in css and "red" not in css


def _jsdom_dir() -> Path | None:
    given = Path(os.environ.get("JSDOM_DIR", "/nonexistent"))
    for candidate in (HERE / "js" / "node_modules", given):
        if (candidate / "jsdom").is_dir():
            return candidate
    return None


def test_the_script_does_what_the_review_page_promises(tmp_path):
    node = shutil.which("node")
    modules = _jsdom_dir()
    if not node or not modules:
        pytest.skip("node or jsdom is not installed: the review script tests did NOT run")
    words = tmp_path / "texts.json"
    words.write_text(json.dumps(TEXTS, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(
        [node, "--test", "--test-reporter=spec", str(HERE / "js" / "pranam_review.test.js")],
        env={**os.environ, "PRANAM_TEXTS": str(words), "NODE_PATH": str(modules)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-2000:]

"""The Pranam Wall page (`/pranam-wall`, Week 15): the words, the page, and the script.

The behaviour is all in `assets/pranam_wall.js`, checked in `tests/js/pranam_wall.test.js` under
Node with jsdom against a fake gateway, microphone, `<audio>` and clock. NOT checked here: a real
microphone or phone, and the Telugu and Hindi wording, which no native reader has read.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from elder_app import elder_app
from elder_app.pages import pranam_wall
from elder_app.pages.pranam_wall_texts import TEXTS

HERE = Path(__file__).resolve().parent
ASSET = HERE.parent / "assets" / "pranam_wall.js"


def test_the_three_languages_say_the_same_things():
    assert set(TEXTS) == {"en", "te", "hi"}
    keys = set(TEXTS["en"])
    for lang, words in TEXTS.items():
        assert set(words) == keys, lang
        assert all(v.strip() for v in words.values()), lang
        assert "{s}" in words["seconds"], lang
    for key in keys:
        assert TEXTS["te"][key] != TEXTS["en"][key], key
        assert TEXTS["hi"][key] != TEXTS["en"][key], key


def test_every_word_the_script_asks_for_exists():
    source = ASSET.read_text(encoding="utf-8")
    asked = set(re.findall(r"\bsay\(\"([a-z_]+)\"\)", source))
    assert asked, 'the script takes its words with say("key")'
    assert asked <= set(TEXTS["en"]), asked - set(TEXTS["en"])
    # the keys the script puts together
    for state in ("being_checked", "on_the_wall", "not_put_on_the_wall", "taken_back"):
        assert f"state_{state}" in TEXTS["en"]
    for key in re.findall(r"\"(n_[a-z_]+)\"", source):
        assert key in TEXTS["en"], key


def test_the_app_serves_the_page():
    routes = set(elder_app.app._unevaluated_pages)
    assert pranam_wall.ROUTE == "/pranam-wall" and "pranam-wall" in routes


def test_the_elder_app_gains_only_an_import_and_one_add_page_line():
    source = Path(elder_app.__file__).read_text(encoding="utf-8")
    lines = [line for line in source.splitlines() if "pranam_wall" in line]
    assert len(lines) == 2, lines
    assert lines[0] == "import elder_app.pages.pranam_wall as pranam_wall_page"
    assert lines[1].startswith("app.add_page(pranam_wall_page.page,")


def test_the_page_hands_the_script_the_gateway_and_the_words():
    rendered = str(pranam_wall.page())
    assert "/pranam_wall.js" in rendered
    assert '"pranam-wall"' in rendered
    assert "data-gateway" in rendered and "data-texts" in rendered


def test_the_page_keeps_nothing_on_the_server():
    """Names, words and recordings stay in the browser: the page has no State at all."""
    source = Path(pranam_wall.__file__).read_text(encoding="utf-8")
    assert "rx.State" not in source
    assert "satsandesh_my_id" not in source


def test_initials_stand_out_on_their_warm_colours():
    source = ASSET.read_text(encoding="utf-8")
    block = re.search(r"var WARM = \[([^\]]*)\]", source).group(1)
    colours = re.findall(r"#([0-9A-Fa-f]{6})", block)
    assert len(colours) >= 4

    def luminance(colour):
        def channel(value):
            c = value / 255
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

        r, g, b = (channel(int(colour[i : i + 2], 16)) for i in (0, 2, 4))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    for colour in colours:
        assert 1.05 / (luminance(colour) + 0.05) >= 4.5, colour


def _jsdom_dir() -> Path | None:
    for candidate in (
        HERE / "js" / "node_modules",
        Path(os.environ.get("JSDOM_DIR", "/nonexistent")),
    ):
        if (candidate / "jsdom").is_dir():
            return candidate
    return None


def test_the_script_does_what_the_wall_promises(tmp_path):
    node = shutil.which("node")
    modules = _jsdom_dir()
    if not node or not modules:
        pytest.skip("node or jsdom is not installed: the wall script tests did NOT run")
    words = tmp_path / "texts.json"
    words.write_text(json.dumps(TEXTS, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(
        [node, "--test", "--test-reporter=spec", str(HERE / "js" / "pranam_wall.test.js")],
        env={**os.environ, "PRANAM_TEXTS": str(words), "NODE_PATH": str(modules)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-2000:]

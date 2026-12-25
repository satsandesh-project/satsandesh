"""/family-setup and /my-photo (Week 13: family onboarding and faces before names).

The behaviour is browser JavaScript (assets/family_setup.js), checked for real under Node with jsdom
in tests/js/family_setup.test.js, which this file runs with the page's own words and settings. The
plain Python checks below always run: the words exist in all three languages, the pages have routes
and are registered, and the sign-in claim code can never reach Reflex State (there is no State on
either page).
"""

import inspect
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import reflex as rx
from elder_app.pages import family_setup, my_photo

HERE = Path(__file__).resolve().parent
ELDER_APP_PY = HERE.parent / "elder_app" / "elder_app.py"
ASSET = HERE.parent / "assets" / "family_setup.js"

TELUGU = re.compile("[\u0c00-\u0c7f]")
DEVANAGARI = re.compile("[\u0900-\u097f]")
LATIN = re.compile("[A-Za-z]")


def test_the_two_pages_have_their_own_routes() -> None:
    assert family_setup.ROUTE == "/family-setup"
    assert my_photo.ROUTE == "/my-photo"
    assert family_setup.TITLE and my_photo.TITLE


def test_the_pages_are_registered_with_one_import_and_one_add_page_line_each() -> None:
    from elder_app import elder_app as main

    source = ELDER_APP_PY.read_text(encoding="utf-8")
    page = "app.add_page({0}_page.page, route={0}_page.ROUTE, title={0}_page.TITLE)"
    assert page.format("family_setup") in source
    assert page.format("my_photo") in source
    # an existing test (test_satsang_elder) pins ONE `from elder_app.pages import` line, so these
    # two are imported the way the Settings page is: `import elder_app.pages.X as X_page`
    for name in ("family_setup", "my_photo"):
        assert f"import elder_app.pages.{name} as {name}_page" in source
        mentions = [ln for ln in source.splitlines() if re.search(rf"\b{name}(_page)?\b", ln)]
        assert len(mentions) == 2, f"{name}: one import line and one add_page line, nothing else"
    routes = set(main.app._unevaluated_pages)
    assert {"family-setup", "my-photo"} <= {r.strip("/") for r in routes}


def test_every_word_is_in_telugu_hindi_and_english_with_the_same_keys() -> None:
    texts = family_setup.TEXTS
    assert set(texts) == {"te", "hi", "en"}
    assert set(texts["te"]) == set(texts["hi"]) == set(texts["en"])
    for lang, script in (("te", TELUGU), ("hi", DEVANAGARI), ("en", LATIN)):
        for key, value in texts[lang].items():
            assert value.strip(), f"{lang}.{key} is empty"
            assert script.search(value), f"{lang}.{key} is not written in its own script: {value!r}"


def test_a_placeholder_in_one_language_is_in_all_three() -> None:
    texts = family_setup.TEXTS
    for key in texts["en"]:
        found = {lang: set(re.findall(r"\{(\w+)\}", texts[lang][key])) for lang in texts}
        assert found["te"] == found["hi"] == found["en"], key


def test_the_language_buttons_are_each_written_in_their_own_script() -> None:
    assert family_setup.LANGUAGE_NAMES == {"te": "తెలుగు", "hi": "हिन्दी", "en": "English"}
    config = family_setup.boot_config()
    assert config["languages"] == family_setup.LANGUAGE_NAMES


def test_there_is_no_hear_it_button_and_no_audio_label_call() -> None:
    text = json.dumps(family_setup.boot_config(), ensure_ascii=False)
    js = ASSET.read_text(encoding="utf-8")
    for source in (text, js):
        assert "audio-labels" not in source
    assert "new Audio" not in js and "<audio" not in js and 'createElement("audio")' not in js


@pytest.mark.parametrize("module", [family_setup, my_photo])
def test_the_pages_have_no_reflex_state_so_a_claim_code_cannot_enter_it(module) -> None:
    states = [
        name
        for name, obj in inspect.getmembers(module, inspect.isclass)
        if issubclass(obj, rx.State) and obj is not rx.State and obj.__module__ == module.__name__
    ]
    assert states == []
    assert "claim_code" not in inspect.getsource(module)


def test_the_page_hands_the_browser_its_settings_and_a_root_to_draw_in() -> None:
    page = family_setup.page()
    assert family_setup.ROOT_ID in json.dumps(page.render(), default=str)
    assert "on_mount" in page.event_triggers, "the script is started when the page mounts"
    script = family_setup.boot_js()
    assert "window.SatFamily.start(config)" in script and "/family_setup.js" in script
    config = family_setup.boot_config()
    assert set(config) >= {"gateway", "texts", "languages", "colors", "root"}
    assert config["root"] == family_setup.ROOT_ID

    assert my_photo.ROOT_ID in json.dumps(my_photo.page().render(), default=str)
    assert "window.SatFamily.startMyPhoto(config)" in family_setup.boot_js(
        my_photo.ROOT_ID, "startMyPhoto"
    )


def test_the_page_script_never_stores_the_code_or_the_qr() -> None:
    js = ASSET.read_text(encoding="utf-8")
    assert "localStorage.setItem" not in js and "sessionStorage.setItem" not in js
    code = "\n".join(line for line in js.splitlines() if not line.lstrip().startswith("//"))
    assert "innerHTML" not in code, "names of circles come from the gateway: text only"
    assert (
        "outerHTML" not in code
        and "insertAdjacentHTML" not in code
        and "document.write" not in code
    )


def test_the_browser_script_checks_run_under_node_with_jsdom() -> None:
    node = shutil.which("node")
    modules = next(
        (
            Path(c)
            for c in (HERE / "js" / "node_modules", os.environ.get("JSDOM_DIR", "/nonexistent"))
            if (Path(c) / "jsdom").is_dir()
        ),
        None,
    )
    if not node or not modules:
        pytest.skip("node or jsdom is not installed: the family screens' browser tests did NOT run")
    out = HERE / "js" / "_family_config.json"
    out.write_text(
        json.dumps(
            {"setup": family_setup.boot_config(), "my_photo": my_photo.boot_config()},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    try:
        result = subprocess.run(
            [node, "--test", str(HERE / "js" / "family_setup.test.js")],
            env={**os.environ, "FAMILY_CONFIG": str(out), "NODE_PATH": str(modules)},
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=240,
        )
    finally:
        out.unlink(missing_ok=True)
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]

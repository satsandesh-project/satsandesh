"""The bhajan karaoke pages (elder_app/pages/karaoke.py, assets/karaoke*.js): every word the screen
asks for exists in English, Hindi and Telugu; the pages are registered at their own routes; the
home screen links to them; the scripts exist; the timing logic passes under Node."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from elder_app.pages import karaoke as page

ASSETS = Path(__file__).resolve().parents[1] / "assets"
JS_TESTS = Path(__file__).resolve().parent / "js"


def test_all_three_languages_have_the_same_words() -> None:
    english = set(page.TEXTS["en"])
    for lang in ("hi", "te"):
        assert set(page.TEXTS[lang]) == english, (lang, set(page.TEXTS[lang]) ^ english)
        assert all(page.TEXTS[lang][key].strip() for key in english), lang


def test_every_word_the_screen_asks_for_exists() -> None:
    source = (ASSETS / "karaoke.js").read_text(encoding="utf-8")
    wanted = set(re.findall(r'\bT\("([a-z_]+)"', source))
    assert wanted and wanted <= set(page.TEXTS["en"]), sorted(wanted - set(page.TEXTS["en"]))


def test_every_word_the_tap_screen_asks_for_exists() -> None:
    source = (ASSETS / "karaoke_tap.js").read_text(encoding="utf-8")
    wanted = set(re.findall(r'\bT\("([a-z_]+)"', source))
    wanted |= set(re.findall(r'"(tap_[a-z_]+)"', source))
    assert {"tap_button", "tap_err_live", "lead", "everyone"} <= wanted
    assert wanted <= set(page.TEXTS["en"]), sorted(wanted - set(page.TEXTS["en"]))


def test_the_admin_page_loads_the_tap_screen_and_the_player_logic() -> None:
    admin = (ASSETS / "karaoke_admin.js").read_text(encoding="utf-8")
    assert '"/karaoke_tap.js"' in admin and '"/karaoke.js"' in admin
    assert "PUT" in (ASSETS / "karaoke_tap.js").read_text(encoding="utf-8")


def test_the_pages_have_their_own_routes_not_api_paths() -> None:
    assert page.ROUTE == "/sing" and page.ADMIN_ROUTE == "/sing-admin"
    for route in (page.ROUTE, page.ADMIN_ROUTE):
        assert not route.startswith("/karaoke"), (
            "the API lives at /karaoke*; Caddy sends it to the gateway"
        )


def test_the_pages_are_registered_and_the_home_screen_links_to_them() -> None:
    from elder_app import elder_app as main

    assert "/sing" in main.app._unevaluated_pages or "sing" in main.app._unevaluated_pages
    assert page.home_card() is not None
    assert "karaoke_home_card()" in Path(main.__file__).read_text(encoding="utf-8")


def test_the_boot_scripts_name_their_files_and_carry_the_words() -> None:
    assert "/karaoke.js" in page.boot_js() and "SatKaraoke" in page.boot_js()
    admin = page.boot_js("SatKaraokeAdmin", "/karaoke_admin.js")
    assert "/karaoke_admin.js" in admin and "SatKaraokeAdmin" in admin
    assert "भजन सत्र" in page.boot_js()
    for name in ("karaoke.js", "karaoke_admin.js", "karaoke_tap.js"):
        assert (ASSETS / name).is_file()


def test_the_admin_token_is_kept_out_of_reflex_state() -> None:
    admin = (ASSETS / "karaoke_admin.js").read_text(encoding="utf-8")
    assert "sessionStorage" in admin and "localStorage" not in admin
    assert "localStorage" not in (ASSETS / "karaoke_tap.js").read_text(encoding="utf-8")


def test_the_timing_logic_passes_under_node() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    result = subprocess.run(
        [node, "--test", str(JS_TESTS / "karaoke.test.js"), str(JS_TESTS / "karaoke_tap.test.js")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-1000:]


def test_the_saved_prefs_keep_the_language_switch_for_other_pages():
    """/sing reads the interface language from localStorage's sat_prefs; the home screen must
    write the switch (`ui`) there, or /sing (and a reload) falls back to the default."""
    from elder_app.elder_app import SYNC_PREFS_JS_TEMPLATE

    assert "ui: prefs.ui" in SYNC_PREFS_JS_TEMPLATE
    js = (Path(__file__).resolve().parent.parent / "assets" / "karaoke.js").read_text(
        encoding="utf-8"
    )
    assert 'prefs.lang === "hi" || prefs.lang === "te"' in js

"""The slide-out menu behind the orange circle, and the pages it opens."""

from elder_app import elder_app as main
from elder_app.elder_app import TEXTS

KEYS = [
    "menu_label",
    "menu_close",
    "menu_chats",
    "menu_groups",
    "menu_bhajan",
    "menu_settings",
    "menu_help",
    "help_1",
    "help_2",
    "help_3",
    "help_4",
    "help_5",
]


def test_every_language_has_the_menu_and_help_words():
    for lang in ("en", "hi", "te"):
        for key in KEYS:
            assert TEXTS[lang].get(key), (lang, key)


def test_the_menu_pages_and_menu_exist():
    assert main.side_menu() is not None
    assert main.help_page() is not None
    assert main.home_screen() is not None


def test_go_page_opens_a_page_and_closes_the_menu():
    state = main.State(_reflex_internal_init=True)
    state.menu_open = True
    state.go_page("groups")
    assert state.page == "groups" and state.menu_open is False
    state.toggle_menu()
    assert state.menu_open is True
    state.close_menu()
    assert state.menu_open is False


def test_orange_circle_first_tap_goes_home_second_tap_within_five_seconds_opens_menu(monkeypatch):
    state = main.State(_reflex_internal_init=True)
    state.page = "help"
    clock = [100.0]
    monkeypatch.setattr(main.time, "monotonic", lambda: clock[0])
    state.tap_circle()
    assert state.page == "home" and state.menu_open is False
    clock[0] += 4.9
    state.tap_circle()
    assert state.menu_open is True
    # the window is used up: the next tap is a first tap again
    state.menu_open = False
    state.page = "chats"
    clock[0] += 1
    state.tap_circle()
    assert state.page == "home" and state.menu_open is False
    # after more than five seconds a tap is a first tap again, not a second one
    clock[0] += 5.1
    state.page = "help"
    state.tap_circle()
    assert state.page == "home" and state.menu_open is False


def test_sound_settings_are_wired_on_the_phone():
    src = open(main.__file__, encoding="utf-8").read()
    assert "readAloudNewMessage(data);" in src  # read aloud, in the phone's own voice
    assert "SpeechSynthesisUtterance" in src
    assert (
        "window.__satPrefs.autoplay &&\n        !dataSaverOn() &&\n        !inQuietHours()" in src
    )  # quiet hours, and the data saver, hold autoplay
    assert '"qs": self.quiet_hours_start_input' in src  # quiet hours reach the chat script


def test_quiet_hours_window_logic_in_node(tmp_path):
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        return
    src = open(main.__file__, encoding="utf-8").read()
    a = src.index("function inQuietHours()")
    b = src.index("window.__satInQuietHours")
    script = tmp_path / "q.js"
    script.write_text(
        "const window = {__satPrefs: {}};\n"
        + src[a:b]
        + """
function at(h, m, qs, qe) {
  window.__satPrefs = {qs, qe};
  const RealDate = Date;
  global.Date = class extends RealDate { constructor() { super(2026, 11, 11, h, m); } };
  const r = inQuietHours();
  global.Date = RealDate;
  return r;
}
console.log(JSON.stringify([
  at(23, 0, "22:00", "07:00"), at(3, 0, "22:00", "07:00"), at(12, 0, "22:00", "07:00"),
  at(13, 0, "13:00", "14:00"), at(14, 0, "13:00", "14:00"), at(12, 0, "", ""),
  at(12, 0, "10:00", "10:00"),
]));
"""
    )
    out = subprocess.run([node, str(script)], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [True, True, False, True, False, False, False]


def test_another_button_in_between_restarts_the_circle_count():
    state = main.State(_reflex_internal_init=True)
    state.tap_circle()
    state.go_page("chats")  # tapped the wrong tile
    state.tap_circle(True)  # one tap: straight back Home, no menu
    assert state.page == "home"
    assert state.menu_open is False
    state.tap_circle(False)  # tapped twice in a row: the menu still opens
    assert state.menu_open is True

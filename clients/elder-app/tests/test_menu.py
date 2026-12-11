"""The slide-out menu behind the orange circle, and the pages it opens."""

from elder_app import elder_app as main
from elder_app.elder_app import TEXTS

KEYS = ["menu_label", "menu_close", "menu_chats", "menu_groups", "menu_bhajan", "menu_settings",
        "menu_help", "help_1", "help_2", "help_3", "help_4", "help_5"]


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

"""The speaker's card on the listen screen: what it says and when it is there.

The reading itself is `test_satsang_cards.py` (the script, under Node). NOT checked here: a real
phone, a listener reading it while the speaker talks, and the Telugu and Hindi wording, which no
native reader has read.
"""

import json

import pytest
from elder_app.pages import satsang_cards, satsang_listen
from elder_app.pages.satsang_cards import (
    CARD_FONT_PX,
    CARD_TEXTS,
    JS_STATUS,
    JS_STOP,
    SatsangCardsState,
    shape,
)


def said(card, lang="en", wait_s=0):
    return json.dumps({"card": card, "wait_s": wait_s, "ended": False, "note": "", "lang": lang})


def a_card(**extra):
    return {
        "id": "c-1",
        "text": "Be steady.",
        "language": "en",
        "in_your_language": True,
        "pending": False,
        "degraded": False,
        "left_s": 90,
        "audio": "none",
        **extra,
    }


def told(raw):
    s = SatsangCardsState()
    s.after_status(raw)
    return s


def script_of(event) -> str:
    return json.loads(str(event.args[0][1]))


def test_the_three_languages_say_the_same_things():
    assert set(CARD_TEXTS) == {"en", "te", "hi"}
    keys = set(CARD_TEXTS["en"])
    for lang, words in CARD_TEXTS.items():
        assert set(words) == keys, lang
        assert all(v.strip() for v in words.values()), lang
    assert CARD_TEXTS["te"]["heading"] != CARD_TEXTS["en"]["heading"] != CARD_TEXTS["hi"]["heading"]


def test_a_card_in_the_listeners_language_is_just_the_words():
    s = told(said(a_card()))
    assert s.show and s.text == "Be steady." and s.note == ""


def test_a_card_being_translated_keeps_the_speakers_words_and_says_so_quietly():
    s = told(said(a_card(in_your_language=False, pending=True)))
    assert s.show and s.text == "Be steady." and s.note == CARD_TEXTS["en"]["pending"]


def test_a_card_whose_translation_failed_says_these_are_the_speakers_own_words():
    s = told(said(a_card(in_your_language=False, degraded=True)))
    assert s.note == CARD_TEXTS["en"]["degraded"]


def test_a_card_in_a_language_that_cannot_be_translated_says_it_is_the_speakers_own():
    s = told(said(a_card(in_your_language=False, language="sa", text="ॐ")))
    assert s.note == CARD_TEXTS["en"]["original"] and s.text_lang == "sa"


@pytest.mark.parametrize("lang", ["te", "hi"])
def test_the_words_around_the_card_are_in_the_listeners_language(lang):
    s = told(said(a_card(in_your_language=False, pending=True), lang=lang))
    assert s.heading == CARD_TEXTS[lang]["heading"] and s.note == CARD_TEXTS[lang]["pending"]


def test_no_card_means_nothing_on_the_screen():
    s = told(said(a_card()))
    s.after_status(said(None))
    assert not s.show and s.text == "" and s.note == ""


def test_a_card_that_is_still_on_its_way_shows_nothing():
    """The stream's delay: the script says no card yet, and the screen shows none."""
    assert not told(said(None, wait_s=12)).show


@pytest.mark.parametrize("raw", ["null", "", "not json", "[]", '{"card": 4}', None])
def test_an_unreadable_answer_changes_nothing(raw):
    s = told(said(a_card()))
    s.after_status(raw)
    assert s.show and s.text == "Be steady."


def test_an_unreadable_answer_is_not_a_card():
    assert shape("null") is None and shape("[]") is None and shape(None) is None


@pytest.mark.parametrize("state", ["none", "loading", "ready", "playing", "failed"])
def test_the_sound_state_comes_through(state):
    assert told(said(a_card(audio=state))).audio == state


def test_an_unknown_sound_state_is_no_sound():
    assert told(said(a_card(audio="surprise"))).audio == "none"


def test_the_tick_reads_the_script_and_leaving_stops_the_sound():
    s = SatsangCardsState()
    assert script_of(s.tick("")) == JS_STATUS
    assert script_of(s.leave()) == JS_STOP
    assert "window.satsangCards" in JS_STATUS and "stop" in JS_STOP


def test_arriving_forgets_the_last_visits_card():
    s = told(said(a_card()))
    s.boot()
    assert not s.show and s.text == ""


def test_the_listen_page_carries_the_reader_and_the_card_sits_under_the_player():
    text = str(satsang_listen.page())
    assert "/satsang_cards.js" in text and "satsang-cards-config" in text
    assert text.index("satsang_cards") < text.index("satsang-audio")
    # the card comes after the play and stop buttons and before the ask button
    assert text.index("window.satsang.stop()") < text.index("aria-live")
    assert text.index("aria-live") < text.index("window.satsangAsk.press()")


def test_the_reader_is_told_whether_the_satsang_is_live():
    text = str(satsang_cards.reader("x", "http://gw", satsang_listen.S.is_live))
    assert "data-live" in text and "is_live" in text


def test_the_sound_button_is_the_browsers_own_tap_and_large():
    button = satsang_cards._sound_button()
    assert "on_click" not in button.event_triggers  # no round trip: a phone wants the touch
    assert "window.satsangCards.play()" in str(button)
    assert int(str(button.style["minHeight"]).strip('"').removesuffix("px")) >= 88


def test_the_card_is_large_high_contrast_and_polite_to_a_screen_reader():
    assert CARD_FONT_PX >= 36
    text = str(satsang_cards.card())
    assert "aria-live" in text and "polite" in text and "lang" in text

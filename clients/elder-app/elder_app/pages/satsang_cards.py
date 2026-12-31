"""The speaker's cards on the listen screen (`satsang_listen.py`): one short card under the player,
in the listener's language, large and high contrast, for a verse or a name the speaker wants
everyone to have in front of them.

**Reading is in the browser** (`assets/satsang_cards.js`): it asks the gateway for the current card
about every 4 s and keeps the listener's id. This file polls `window.satsangCards.status()` once a
second and chooses the words. It keeps no id and no audio.

What the screen does, and why (OPEN_QUESTIONS, Week 12, W12-3 to W12-7):

- the card is under the player and says it is from the speaker; nothing else on the screen moves;
- while the translation is still being made, the speaker's own words are shown with a quiet
  "translating" line, and the translation replaces them on a later read;
- if the translation could not be made, or the language cannot be translated, the speaker's own
  words stay, with a plain line saying so;
- the sound is a button, only offered when there is one, and starts only on a tap;
- a card that is on its way (the stream's delay) shows nothing at all: the listener would otherwise
  read words the speaker has not said yet from their point of view.

The words are in English, Telugu and Hindi. **No native reader has read the Telugu or the Hindi.**
"""

from __future__ import annotations

import json

import reflex as rx

from elder_app.pages.satsang_common import COLOR, LISTEN_TICK_MS

JS_STATUS = "JSON.stringify(window.satsangCards ? window.satsangCards.status() : null)"
JS_STOP = "window.satsangCards && window.satsangCards.stop()"

CARD_FONT_PX = 40

CARD_TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "heading": "From the speaker",
        "pending": "Translating…",
        "degraded": "The translation is not ready, so these are the speaker's own words.",
        "original": "These are the speaker's own words.",
        "hear": "▶ Hear it",
        "hear_stop": "■ Stop",
        "hear_loading": "Getting the sound…",
        "hear_failed": "The sound could not be played.",
    },
    "te": {
        "heading": "వక్త నుండి",
        "pending": "అనువదిస్తున్నాము…",
        "degraded": "అనువాదం ఇంకా సిద్ధం కాలేదు, కాబట్టి ఇవి వక్త స్వంత మాటలు.",
        "original": "ఇవి వక్త స్వంత మాటలు.",
        "hear": "▶ వినండి",
        "hear_stop": "■ ఆపండి",
        "hear_loading": "శబ్దం సిద్ధమవుతోంది…",
        "hear_failed": "శబ్దాన్ని వినిపించలేకపోయాము.",
    },
    "hi": {
        "heading": "वक्ता की ओर से",
        "pending": "अनुवाद हो रहा है…",
        "degraded": "अनुवाद अभी तैयार नहीं है, इसलिए ये वक्ता के अपने शब्द हैं।",
        "original": "ये वक्ता के अपने शब्द हैं।",
        "hear": "▶ सुनें",
        "hear_stop": "■ रोकें",
        "hear_loading": "आवाज़ तैयार हो रही है…",
        "hear_failed": "आवाज़ चल नहीं सकी।",
    },
}

# The three kinds of "this is not in your language" and the line each gets.
_AUDIO_STATES = ("none", "loading", "ready", "playing", "failed")


def words_for(code: object) -> dict[str, str]:
    return CARD_TEXTS.get(code, CARD_TEXTS["en"])  # type: ignore[arg-type]


def shape(raw: str) -> dict[str, str | bool] | None:
    """What the script said, as the few fields the screen needs; None when there is no card (or the
    answer is not something this screen understands: it keeps what it had)."""
    try:
        data = json.loads(raw)
        words = words_for(data.get("lang"))
        card = data.get("card")
    except (TypeError, ValueError, AttributeError):
        return None
    if card is not None and not isinstance(card, dict):
        return None
    text = str(card.get("text") or "") if card else ""
    if not text:
        return {"show": False, "text": "", "lang": "", "note": "", "audio": "none", "heading": ""}
    if card.get("pending"):
        note = words["pending"]
    elif card.get("degraded"):
        note = words["degraded"]
    elif not card.get("in_your_language"):
        note = words["original"]
    else:
        note = ""
    audio = card.get("audio")
    return {
        "show": True,
        "text": text,
        "lang": str(card.get("language") or ""),
        "note": note,
        "audio": audio if audio in _AUDIO_STATES else "none",
        "heading": words["heading"],
        "hear": words["hear"],
        "hear_stop": words["hear_stop"],
        "hear_loading": words["hear_loading"],
        "hear_failed": words["hear_failed"],
    }


class SatsangCardsState(rx.State):
    """What the card on the listen screen shows. Overwritten by every look at the script."""

    show: bool = False
    heading: str = CARD_TEXTS["en"]["heading"]
    text: str = ""
    text_lang: str = "en"
    note: str = ""
    audio: str = "none"
    hear: str = CARD_TEXTS["en"]["hear"]
    hear_stop: str = CARD_TEXTS["en"]["hear_stop"]
    hear_loading: str = CARD_TEXTS["en"]["hear_loading"]
    hear_failed: str = CARD_TEXTS["en"]["hear_failed"]

    def boot(self):
        self.reset()

    def tick(self, _now: str = ""):
        return rx.call_script(JS_STATUS, callback=SatsangCardsState.after_status)

    def leave(self):
        return rx.call_script(JS_STOP)

    def after_status(self, raw: str):
        shown = shape(raw)
        if shown is None:
            return
        self.show = bool(shown["show"])
        self.text = str(shown["text"])
        self.text_lang = str(shown["lang"]) or "en"
        self.note = str(shown["note"])
        self.audio = str(shown["audio"])
        if self.show:
            self.heading = str(shown["heading"])
            self.hear = str(shown["hear"])
            self.hear_stop = str(shown["hear_stop"])
            self.hear_loading = str(shown["hear_loading"])
            self.hear_failed = str(shown["hear_failed"])


C = SatsangCardsState


def reader(session_id, gateway_url: str, live) -> rx.Component:
    """What must be on the page whether or not a card is: the script, the facts it reads (the
    satsang, the gateway, whether it is live) and the clock."""
    return rx.fragment(
        rx.script(src="/satsang_cards.js"),
        rx.el.div(
            id="satsang-cards-config",
            custom_attrs={
                "data-gateway": gateway_url,
                "data-session": session_id,
                "data-live": rx.cond(live, "1", "0"),
            },
            on_mount=C.boot,
            on_unmount=C.leave,
            style={"display": "none"},
        ),
        rx.moment(interval=LISTEN_TICK_MS, on_change=C.tick, style={"display": "none"}),
    )


def _sound_button() -> rx.Component:
    """Its click is the browser's own: a phone only starts sound that a touch asked for."""
    return rx.button(
        rx.cond(C.audio == "playing", C.hear_stop, C.hear),
        type="button",
        custom_attrs={"onClick": rx.Var("() => window.satsangCards.play()")},
        style={
            "min_height": "88px",
            "min_width": "200px",
            "font_size": "28px",
            "font_weight": "800",
            "border_radius": "20px",
            "cursor": "pointer",
            "background": COLOR["card"],
            "color": COLOR["ink"],
            "border": f"3px solid {COLOR['ink']}",
        },
    )


def card() -> rx.Component:
    """The card, or nothing."""
    return rx.cond(
        C.show,
        rx.box(
            rx.text(
                C.heading,
                style={"font_size": "22px", "font_weight": "700", "color": COLOR["muted"]},
            ),
            rx.text(
                C.text,
                custom_attrs={"lang": C.text_lang},
                style={
                    "font_size": f"{CARD_FONT_PX}px",
                    "font_weight": "800",
                    "line_height": "1.35",
                    "overflow_wrap": "anywhere",
                    "color": COLOR["ink"],
                },
            ),
            rx.cond(
                C.note != "",
                rx.text(C.note, style={"font_size": "22px", "color": COLOR["muted"]}),
                rx.fragment(),
            ),
            rx.cond(
                (C.audio == "ready") | (C.audio == "playing"),
                _sound_button(),
                rx.fragment(),
            ),
            rx.cond(
                C.audio == "loading",
                rx.text(C.hear_loading, style={"font_size": "22px", "color": COLOR["muted"]}),
                rx.fragment(),
            ),
            rx.cond(
                C.audio == "failed",
                rx.text(C.hear_failed, style={"font_size": "22px", "color": COLOR["muted"]}),
                rx.fragment(),
            ),
            custom_attrs={"role": "status", "aria-live": "polite"},
            style={
                "display": "flex",
                "flex_direction": "column",
                "gap": "12px",
                "width": "100%",
                "box_sizing": "border-box",
                "padding": "20px 24px",
                "border_radius": "20px",
                "background": COLOR["white"],
                "border": f"4px solid {COLOR['ink']}",
            },
        ),
        rx.fragment(),
    )

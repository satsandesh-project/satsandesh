"""One event (`/calendar/<id>`): what a calendar notification opens. The title and date very large,
the reminder's words, and one big button that plays them.

- **The sound never starts by itself.** Browsers block it until a tap, so the screen offers a button
  and does not pretend otherwise. The button's `onClick` is the browser's own
  (`window.satsandeshCalendar.play()`), because a round trip to this server would lose the tap.
- **No `<audio src>`.** The recording needs the sign-in header, so assets/calendar.js fetches it
  and plays it from memory. The button appears only once it is there.
- Leaving the page stops it. An event that is unknown, or not this elder's to see, is one calm
  sentence and a way to the calendar.
"""

from __future__ import annotations

import json
import re

import reflex as rx

from elder_app.pages.calendar import FONT, big_button, js_calendar, message
from elder_app.pages.calendar_texts import TEXTS
from elder_app.pages.satsang_common import COLOR, GATEWAY_PUBLIC_URL

ROUTE = "/calendar/[event_id]"
TITLE = "Calendar"
_VALID_ID = re.compile(r"[A-Za-z0-9-]{1,64}")


class CalendarEventState(rx.State):
    """What the screen shows. No id of a person and no sound: those stay in the browser."""

    phase: str = "loading"  # loading | ready | gone | load_error | need_identity
    lang: str = "en"
    t: dict[str, str] = TEXTS["en"]
    valid_id: bool = False
    title: str = ""
    date_text: str = ""
    time: str = ""
    place: str = ""
    cancelled: bool = False
    words: str = ""
    english_note: str = ""
    show_play: bool = False
    sound_waiting: bool = False
    _sid: str = ""

    def open_event(self, event_id: str):
        """The id from the address, checked once, so no other code has to check it again."""
        self.valid_id = bool(_VALID_ID.fullmatch(event_id))
        self._sid = event_id if self.valid_id else ""
        self.phase = "loading" if self.valid_id else "gone"

    def boot(self):
        self.reset()  # Reflex keeps state between visits; this screen starts from nothing
        self.open_event(str(self.router._page.params.get("event_id", "")))
        return self.load()

    def load(self):
        if self.valid_id:
            self.phase = "loading"
        # an address that is not an id asks the script for nothing but the elder's language
        script = js_calendar(f"window.satsandeshCalendar.event({json.dumps(self._sid)})")
        return rx.call_script(script, callback=CalendarEventState.after_event)

    def after_event(self, raw: str):
        try:
            data = json.loads(raw)
            ok, status = bool(data["ok"]), data["status"]
        except (TypeError, ValueError, KeyError):
            data, ok, status = {"id": self._sid}, False, 0
        if data.get("id") != self._sid:
            return None
        self.lang = data.get("lang") if data.get("lang") in TEXTS else self.lang
        self.t = TEXTS[self.lang]
        self.show_play = self.sound_waiting = False
        if not ok:
            if data.get("detail") == "no_identity":
                self.phase = "need_identity"
            else:
                gone = not self.valid_id or status in (403, 404, 422)
                self.phase = "gone" if gone else "load_error"
            return None
        event = data.get("event") or {}
        self.phase = "ready"
        self.title = str(event.get("title") or "")
        self.date_text = str(event.get("date_text") or "")
        self.time = str(event.get("time") or "")
        self.place = str(event.get("place") or "")
        self.cancelled = bool(event.get("cancelled"))
        self.words = str(event.get("words") or "")
        other_language = self.words and not event.get("translated") and self.lang != "en"
        self.english_note = self.t["english_note"] if other_language else ""
        if not (event.get("has_audio") and self.words):
            return None
        self.sound_waiting = True
        script = js_calendar(f"window.satsandeshCalendar.sound({json.dumps(self._sid)})")
        return rx.call_script(script, callback=CalendarEventState.after_sound)

    def after_sound(self, raw: str):
        try:
            data = json.loads(raw)
            here = bool(data["ok"]) and data["id"] == self._sid
        except (TypeError, ValueError, KeyError):
            here = False
        self.sound_waiting = False
        self.show_play = here

    def leave(self):
        return rx.call_script("window.satsandeshCalendar && window.satsandeshCalendar.hush()")


S = CalendarEventState


def _big(value, size: str, **style) -> rx.Component:
    return rx.text(
        value,
        style={
            "font_size": size,
            "line_height": "1.35",
            "overflow_wrap": "anywhere",
            "width": "100%",
            **style,
        },
    )


def _ready() -> rx.Component:
    return rx.vstack(
        rx.heading(
            S.title,
            as_="h1",
            style={
                # very large, but never so large that a word has to be cut in two
                "font_size": "clamp(2rem, 14vw, 2.75rem)",
                "line_height": "1.3",
                "margin": "0",
                "overflow_wrap": "anywhere",
                "width": "100%",
            },
        ),
        _big(S.date_text, "2rem", font_weight="800"),
        _big(S.time, "1.6rem"),
        _big(S.place, "1.6rem"),
        rx.cond(
            S.cancelled,
            _big(S.t["cancelled"], "1.75rem", font_weight="800", color=COLOR["warn_ink"]),
            rx.fragment(),
        ),
        rx.cond(
            S.show_play,
            big_button(
                S.t["play"],
                custom_attrs={"onClick": rx.Var("() => window.satsandeshCalendar.play()")},
                style={"min_height": "112px", "font_size": "2rem", "border_radius": "24px"},
            ),
            rx.fragment(),
        ),
        rx.cond(S.sound_waiting, _big(S.t["sound_wait"], "1.4rem"), rx.fragment()),
        rx.cond(
            S.words != "",
            rx.box(
                _big(S.words, "1.75rem"),
                _big(S.english_note, "1.25rem", color=COLOR["muted"]),
                style={
                    "width": "100%",
                    "box_sizing": "border-box",
                    "padding": "16px",
                    "border_radius": "20px",
                    "background": COLOR["card"],
                    "border": f"2px solid {COLOR['border']}",
                },
            ),
            rx.fragment(),
        ),
        spacing="4",
        width="100%",
        align="start",
    )


def page() -> rx.Component:
    calm = rx.match(
        S.phase,
        ("loading", _big(S.t["loading"], "1.6rem")),
        ("gone", message(S.t["gone_title"], S.t["gone_body"])),
        (
            "need_identity",
            message(
                S.t["need_identity_title"],
                S.t["need_identity_body"],
                rx.link(S.t["open_home"], href="/", style={"font_size": "1.5rem"}),
            ),
        ),
        (
            "load_error",
            message(
                S.t["event_error_title"],
                S.t["load_error_body"],
                big_button(S.t["try_again"], on_click=S.load),
            ),
        ),
        _ready(),
    )
    return rx.box(
        rx.script(src="/calendar.js"),
        rx.el.div(id="calendar-config", custom_attrs={"data-gateway": GATEWAY_PUBLIC_URL}),
        rx.vstack(
            calm,
            rx.link(
                S.t["back_calendar"],
                href="/calendar",
                style={
                    "display": "block",
                    "font_size": "1.5rem",
                    "font_weight": "800",
                    "color": COLOR["primary"],
                    "padding": "16px 0",
                },
            ),
            spacing="4",
            width="100%",
            style={"max_width": "560px", "margin": "0 auto", "padding": "24px 16px 128px"},
        ),
        on_mount=S.boot,
        on_unmount=S.leave,
        custom_attrs={"lang": S.lang},
        style={
            "min_height": "100vh",
            "background": COLOR["canvas"],
            "font_family": FONT,
            "color": COLOR["ink"],
        },
    )

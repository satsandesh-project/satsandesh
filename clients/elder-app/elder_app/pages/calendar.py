"""The elder's calendar (`/calendar`): the month as a grid, and under it the month's events as large
cards. One event has its own screen (`calendar_event.py`); its words are in `calendar_texts.py`.

What the browser does (the requests, the month and weekday names) is assets/calendar.js. "Remind me"
is the satsang list's: assets/satsang_remind.js and its `#satsang-remind-config` element, with the
one service worker. Permission is asked only by the button's own tap.

A day with an event is filled **and** carries a shape (◆, or ✕ when cancelled), so colour is never
the only sign; today is outlined. Sizes are in rem, so the elder's text size setting applies.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

import reflex as rx

from elder_app.pages.calendar_texts import TEXTS
from elder_app.pages.satsang_common import (
    COLOR,
    GATEWAY_PUBLIC_URL,
    JS_REMIND_CHECK,
    JS_REMIND_STATUS,
    LISTEN_TICK_MS,
)

ROUTE = "/calendar"
TITLE = "Calendar"
FONT = "Mulish, 'Noto Sans Telugu', system-ui, sans-serif"
IST = timezone(timedelta(hours=5, minutes=30))
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_REMIND = {"off", "working", "on", "denied", "unsupported", "unavailable", "failed"}


def js_calendar(expression: str) -> str:
    """Run `expression` once assets/calendar.js is there (it may still be loading)."""
    return (
        "(function f(n){ if (window.satsandeshCalendar) return "
        + expression
        + "; return n ? new Promise(function(r){ setTimeout(function(){ r(f(n - 1)); }, 300); })"
        " : ''; })(20)"
    )


def step(year: int, month: int, delta: int) -> tuple[int, int]:
    year_part, month_index = divmod(month - 1 + delta, 12)
    return year + year_part, month_index + 1


def grid(year: int, month: int, items: list[dict], today: str) -> list[dict[str, Any]]:
    """Whole weeks, Sunday first; the cells before the 1st and after the last day are blank."""
    first = date(year, month, 1)
    days = (date(*step(year, month, 1), 1) - first).days
    blank = {"day": "", "date": "", "kind": "", "mark": "", "today": False, "label": ""}
    cells = [blank] * ((first.weekday() + 1) % 7)
    for number in range(1, days + 1):
        iso = first.replace(day=number).isoformat()
        here = [i for i in items if i["date"] == iso]
        kind = "" if not here else "event"
        if here and all(i["cancelled"] for i in here):
            kind = "cancelled"
        cells.append(
            {
                "day": str(number),
                "date": iso,
                "kind": kind,
                "mark": {"event": "◆", "cancelled": "✕", "": ""}[kind],
                "today": iso == today,
                "label": " ".join([str(number), *[str(i["title"]) for i in here]]),
            }
        )
    return cells + [blank] * (-len(cells) % 7)


def _decode(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


class CalendarState(rx.State):
    """What the month screen shows. No id of a person: only dates, titles, places and times."""

    status: str = "loading"  # loading | ready | error
    lang: str = "en"
    t: dict[str, str] = TEXTS["en"]
    year: int = 2027
    month: int = 1
    heading: str = ""
    weekdays: list[str] = []
    cells: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    empty_text: str = ""
    next_label: str = ""
    error_title: str = ""
    error_body: str = ""
    remind_text: str = ""
    remind_button: bool = False
    remind_waiting: bool = True
    _ahead_year: int = 0
    _ahead_month: int = 0

    def boot(self):
        self.reset()  # Reflex keeps state between visits; this screen starts from nothing
        now = datetime.now(IST)
        self.year, self.month = now.year, now.month
        return [rx.call_script(JS_REMIND_CHECK), self.load()]

    def load(self):
        self.status = "loading"
        script = js_calendar(f"window.satsandeshCalendar.month({self.year}, {self.month})")
        return rx.call_script(script, callback=CalendarState.after_load)

    def _go(self, year: int, month: int):
        self.year, self.month, self.status = year, month, "loading"
        self.heading, self.cells, self.items = "", [], []
        self.empty_text = self.next_label = ""
        return self.load()

    def previous(self):
        return self._go(*step(self.year, self.month, -1))

    def next_month(self):
        return self._go(*step(self.year, self.month, 1))

    def go_to_next(self):
        if not self._ahead_year:
            return None
        return self._go(self._ahead_year, self._ahead_month)

    def after_load(self, raw: str):
        data = _decode(raw)
        asked = (data.get("year"), data.get("month"))
        if None not in asked and asked != (self.year, self.month):
            return  # an answer for a month the elder has already left
        self.lang = data.get("lang") if data.get("lang") in TEXTS else self.lang
        self.t = TEXTS[self.lang]
        if not data.get("ok"):
            key = "need_identity" if data.get("detail") == "no_identity" else "load_error"
            self.status = "error"
            self.error_title, self.error_body = self.t[f"{key}_title"], self.t[f"{key}_body"]
            return
        items = data.get("items") or []
        self.status = "ready"
        self.heading = str(data.get("title") or "")
        self.weekdays = list(data.get("weekdays") or [])
        self.cells = grid(self.year, self.month, items, str(data.get("today") or ""))
        self.items = [_card(item, self.t) for item in items]
        ahead = data.get("next") or {}
        self._ahead_year, self._ahead_month = ahead.get("year", 0), ahead.get("month", 0)
        self.next_label = self.t["go_next"].format(month=ahead["name"]) if ahead else ""
        self.empty_text = "" if items else self.t["empty" if ahead else "empty_all"]

    def show_day(self, day: str):
        if not _DAY.fullmatch(day):
            return None
        return rx.call_script(js_calendar(f"window.satsandeshCalendar.show({json.dumps(day)})"))

    # -- "Remind me": assets/satsang_remind.js ----------------------------------------------

    def remind_tick(self, _now: str = ""):
        return rx.call_script(JS_REMIND_STATUS, callback=CalendarState.after_remind)

    def after_remind(self, raw: str):
        state = _decode(raw).get("state")
        if state is None:
            return
        known = state in _REMIND
        self.remind_waiting = not (state == "no_identity" or (known and state != "working"))
        self.remind_text = self.t[f"remind_{state}"] if known else ""
        self.remind_button = state in ("off", "failed")

    def remind_tapped(self):
        self.remind_waiting = True


def _card(item: dict[str, Any], t: dict[str, str]) -> dict[str, Any]:
    cancelled = bool(item.get("cancelled"))
    return {
        "href": f"{ROUTE}/{item['id']}",
        "anchor": f"event-on-{item['date']}",
        "day": str(item["day"]),
        "weekday": item.get("weekday", ""),
        "title": item.get("title", ""),
        "time": item.get("time", ""),
        "place": item.get("place", ""),
        "cancelled": cancelled,
        "note": t["cancelled"] if cancelled else "",
    }


S = CalendarState


def big_button(label, **props) -> rx.Component:
    style = {
        "min_height": "64px",
        "width": "100%",
        "height": "auto",
        "padding": "8px 16px",
        "font_size": "1.5rem",
        "font_weight": "800",
        "line_height": "1.4",
        "max_width": "100%",
        "white_space": "normal",
        "border_radius": "16px",
        "cursor": "pointer",
        "background": COLOR["green"],
        "color": COLOR["white"],
    }
    style.update(props.pop("style", {}))
    return rx.button(label, type="button", style=style, **props)


def message(title, body, *more) -> rx.Component:
    return rx.vstack(
        rx.text(title, style={"font_size": "1.75rem", "font_weight": "800", "line_height": "1.4"}),
        rx.text(body, style={"font_size": "1.5rem", "line_height": "1.4"}),
        *more,
        spacing="3",
        width="100%",
        style={
            "padding": "20px",
            "border_radius": "16px",
            "background": COLOR["warn_bg"],
            "color": COLOR["warn_ink"],
        },
    )


_CELL = {
    "display": "flex",
    "flex_direction": "column",
    "align_items": "center",
    "justify_content": "center",
    "min_height": "52px",
    "min_width": "0",
    "height": "auto",
    "width": "100%",
    "padding": "2px 0",
    "box_sizing": "border-box",
    "border_radius": "10px",
    "font_family": FONT,
    "font_size": "1.15rem",
    "font_weight": "800",
    "line_height": "1.1",
}


def _day(cell) -> rx.Component:
    outline = rx.cond(cell["today"], f"4px solid {COLOR['ink']}", "2px solid transparent")
    inside = (
        rx.el.span(cell["day"]),
        rx.el.span(cell["mark"], custom_attrs={"aria-hidden": "true"}),
    )
    return rx.cond(
        cell["kind"] != "",
        rx.el.button(
            *inside,
            type="button",
            aria_label=cell["label"],
            on_click=S.show_day(cell["date"]),
            style={
                **_CELL,
                "border": outline,
                "cursor": "pointer",
                "color": COLOR["white"],
                "background": rx.cond(cell["kind"] == "event", COLOR["primary"], COLOR["muted"]),
            },
        ),
        rx.el.div(
            *inside,
            style={
                **_CELL,
                "border": outline,
                "background": rx.cond(cell["day"] != "", COLOR["card"], "transparent"),
            },
        ),
    )


_SEVEN = {
    "display": "grid",
    "grid_template_columns": "repeat(7, minmax(0, 1fr))",
    "gap": "3px",
    "width": "100%",
}


def _grid() -> rx.Component:
    weekday = {
        "text_align": "center",
        # seven names share the width of a phone, so they stop growing before they collide;
        # each card below spells its weekday out at full size
        "font_size": "min(0.8rem, 4vw)",
        "font_weight": "700",
        "overflow": "hidden",
        "white_space": "nowrap",
    }
    return rx.vstack(
        rx.el.div(rx.foreach(S.weekdays, lambda w: rx.el.span(w, style=weekday)), style=_SEVEN),
        rx.el.div(rx.foreach(S.cells, _day), style=_SEVEN),
        rx.text(S.t["legend"], style={"font_size": "1.1rem", "color": COLOR["muted"]}),
        spacing="2",
        width="100%",
    )


def _event_card(item) -> rx.Component:
    line = {"font_size": "1.5rem", "color": COLOR["muted"], "line_height": "1.35"}
    return rx.el.div(
        rx.link(
            rx.hstack(
                rx.vstack(
                    rx.text(
                        item["day"],
                        style={"font_size": "3rem", "font_weight": "800", "line_height": "1"},
                    ),
                    rx.text(item["weekday"], style={"font_size": "1.25rem"}),
                    spacing="1",
                    align="center",
                ),
                rx.vstack(
                    rx.text(
                        item["title"],
                        style={"font_size": "1.75rem", "font_weight": "800", "line_height": "1.3"},
                    ),
                    rx.text(item["time"], style=line),
                    rx.text(item["place"], style=line),
                    rx.cond(
                        item["cancelled"],
                        rx.text(
                            item["note"],
                            style={
                                "font_size": "1.5rem",
                                "font_weight": "800",
                                "color": COLOR["warn_ink"],
                            },
                        ),
                        rx.fragment(),
                    ),
                    spacing="1",
                    align="start",
                    style={"min_width": "0", "overflow_wrap": "anywhere", "flex": "1 1 9rem"},
                ),
                spacing="4",
                align="start",
                wrap="wrap",
            ),
            href=item["href"],
            underline="none",
            style={
                "display": "block",
                "min_height": "88px",
                "width": "100%",
                "box_sizing": "border-box",
                "padding": "16px",
                "border_radius": "20px",
                "background": COLOR["card"],
                "color": COLOR["ink"],
                "border": f"2px solid {COLOR['border']}",
            },
        ),
        id=item["anchor"],
        style={"width": "100%", "scroll_margin_top": "12px"},
    )


def _month() -> rx.Component:
    return rx.vstack(
        _grid(),
        rx.heading(
            S.t["this_month"],
            as_="h2",
            style={
                "font_size": "1.5rem",
                "line_height": "1.4",
                "margin": "8px 0 0",
                "color": COLOR["ink"],
            },
        ),
        rx.cond(
            S.items.length() > 0,
            rx.vstack(rx.foreach(S.items, _event_card), spacing="3", width="100%"),
            rx.vstack(
                rx.text(S.empty_text, style={"font_size": "1.6rem", "line_height": "1.4"}),
                rx.cond(
                    S.next_label != "",
                    big_button(S.next_label, on_click=S.go_to_next),
                    rx.fragment(),
                ),
                spacing="3",
                width="100%",
            ),
        ),
        spacing="3",
        width="100%",
    )


def _reminder() -> rx.Component:
    """The "Remind me" card. The click is the browser's own (assets/satsang_remind.js)."""
    return rx.cond(
        S.remind_text != "",
        rx.vstack(
            rx.cond(
                S.remind_button,
                rx.box(
                    big_button(
                        S.t["remind_button"],
                        custom_attrs={"onClick": rx.Var("() => window.satsangRemind.enable()")},
                    ),
                    on_click=S.remind_tapped,
                    width="100%",
                ),
                rx.fragment(),
            ),
            rx.text(S.remind_text, style={"font_size": "1.4rem", "line_height": "1.4"}),
            spacing="3",
            width="100%",
            style={
                "padding": "16px",
                "box_sizing": "border-box",
                "border_radius": "20px",
                "background": COLOR["gold"],
                "color": COLOR["ink"],
            },
        ),
        rx.fragment(),
    )


def page() -> rx.Component:
    # side by side, and one under the other when large text no longer fits
    arrow = {"font_size": "1.25rem", "background": COLOR["primary"], "flex": "1 1 9rem"}
    arrow["padding"] = "8px 4px"
    return rx.box(
        rx.script(src="/satsang_remind.js"),
        rx.script(src="/calendar.js"),
        rx.el.div(id="satsang-remind-config", custom_attrs={"data-gateway": GATEWAY_PUBLIC_URL}),
        rx.el.div(id="calendar-config", custom_attrs={"data-gateway": GATEWAY_PUBLIC_URL}),
        rx.cond(
            S.remind_waiting,
            rx.moment(interval=LISTEN_TICK_MS, on_change=S.remind_tick, style={"display": "none"}),
            rx.fragment(),
        ),
        rx.vstack(
            rx.link(
                S.t["back_home"],
                href="/",
                style={"font_size": "1.5rem", "color": COLOR["primary"], "font_weight": "700"},
            ),
            rx.heading(
                rx.cond(S.heading != "", S.heading, S.t["heading"]),
                as_="h1",
                style={"font_size": "2.25rem", "margin": "0", "line_height": "1.3"},
            ),
            rx.hstack(
                big_button(S.t["previous"], on_click=S.previous, style=arrow),
                big_button(S.t["next"], on_click=S.next_month, style=arrow),
                spacing="3",
                width="100%",
                wrap="wrap",
            ),
            rx.cond(
                S.status == "loading",
                rx.text(S.t["loading"], style={"font_size": "1.6rem"}),
                rx.cond(
                    S.status == "error",
                    message(
                        S.error_title,
                        S.error_body,
                        big_button(S.t["try_again"], on_click=S.load),
                    ),
                    _month(),
                ),
            ),
            _reminder(),
            spacing="4",
            width="100%",
            style={"max_width": "560px", "margin": "0 auto", "padding": "20px 12px 128px"},
        ),
        on_mount=S.boot,
        custom_attrs={"lang": S.lang},
        style={
            "min_height": "100vh",
            "background": COLOR["canvas"],
            "font_family": FONT,
            "color": COLOR["ink"],
        },
    )

"""The calendar admin page (`/calendar-admin`): type an event, listen to each language, publish.

Signing in is `/satsang-admin`'s: the token is typed into an uncontrolled field, kept by the browser
in sessionStorage under the same key (one sign-in serves both pages) and sent only as the
Authorization header. **It never enters `State`**, and neither does a recording: the requests, the
form and the sound are all in assets/calendar.js.

**Publishing.** Every recording that exists must have been played to the end first. A missing one
needs its own tick. While the voices are still being made the gateway refuses, and the screen looks
again by itself. Changing a published event warns first: it goes back to draft.

The words are in calendar_admin_texts.py; the Telugu and Hindi have not been read by a native
reader. Sizes are in rem, so a larger text size setting applies.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import reflex as rx

from elder_app.pages.calendar import IST, js_calendar, step
from elder_app.pages.calendar_admin_texts import LANGUAGES, TEXTS
from elder_app.pages.satsang_admin_texts import NATIVE_NAMES
from elder_app.pages.satsang_common import COLOR, GATEWAY_PUBLIC_URL

ROUTE = "/calendar-admin"
TITLE = "Calendar admin"
SPOKEN = ("te", "hi")
_STATES = ("draft", "scheduled", "sent", "missed", "cancelled")
_STATE_BG = {
    "draft": COLOR["primary"],
    "scheduled": COLOR["green"],
    "sent": COLOR["muted"],
    "missed": COLOR["live"],
    "cancelled": COLOR["muted"],
}
_BY_DETAIL = {
    "no_token": "f_no_token",
    "empty": "f_empty",
    "network": "f_network",
    "invalid:date": "f_date",
    "invalid:title": "f_title",
    "invalid:sentence": "f_sentence",
    "invalid:when": "f_when",
    "unchanged": "f_unchanged",
    "not_heard": "f_not_heard",
    "needs_tick": "f_missing",
    "still_making": "f_still_making",
}
_BY_STATUS = {401: "f_401", 403: "f_403", 404: "f_404", 409: "f_changed"}


def _decode(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        parsed = None
    if not isinstance(parsed, dict):
        return {"ok": False, "status": 0, "detail": ""}
    return parsed


def failure_key(data: dict[str, Any]) -> str:
    """Which sentence explains a refusal. The server's own words are never shown."""
    detail, status = str(data.get("detail") or ""), data.get("status")
    if detail in _BY_DETAIL:
        return _BY_DETAIL[detail]
    if status == 422 and "after" in detail:
        return "f_due_after"
    return _BY_STATUS.get(status, "f_other")


def _admin(call: str, callback=None):
    script = js_calendar(f"window.satsandeshCalendar.admin.{call}")
    if callback is None:
        return rx.call_script(script)
    return rx.call_script(script, callback=callback)


class CalendarAdminState(rx.State):
    """What the screen shows. No token and no sound: see the module docstring."""

    signed_in: bool = False
    lang: str = "en"
    notice: str = ""
    notice_is_error: bool = False
    year: int = 2027
    month: int = 1
    heading: str = ""
    rows: list[dict[str, Any]] = []
    editing_id: str = ""
    confirm_id: str = ""
    confirm_text: str = ""
    review_id: str = ""
    review_title: str = ""
    review_rows: list[dict[str, Any]] = []
    missing_text: str = ""
    send_note: str = ""
    making: bool = False
    tick: bool = False
    publish_ready: bool = False
    _missing: list[str] = []

    def _say(self, key: str, *, error: bool = False) -> None:
        self.notice = TEXTS[self.lang][key] if key else ""
        self.notice_is_error = error

    def _refused(self, data: dict[str, Any]) -> None:
        self._say(failure_key(data), error=True)

    # -- opening the page, signing in and out -----------------------------------------------

    def boot(self):
        self.reset()
        now = datetime.now(IST)
        self.year, self.month = now.year, now.month
        return _admin("boot()", CalendarAdminState.after_boot)

    def after_boot(self, raw: str):
        data = _decode(raw)
        if data.get("lang") in LANGUAGES:
            self.lang = data["lang"]
        self.signed_in = bool(data.get("signed_in"))
        return self.load() if self.signed_in else None

    def sign_in(self):
        return _admin("signIn()", CalendarAdminState.after_sign_in)

    def after_sign_in(self, raw: str):
        data = _decode(raw)
        if not data.get("ok"):
            self._refused(data)
            return None
        self.signed_in = True
        self._say("")
        return self.load()

    def _forget(self) -> None:
        self.signed_in = False
        self.rows, self.editing_id, self.confirm_id, self.confirm_text = [], "", "", ""
        self.close_review()

    def sign_out(self):
        self._forget()
        self._say("")
        return _admin("signOut()")

    def set_lang(self, code: str):
        """An old notice, question or review would stay in the old language: they are closed, and
        the list is read again because its dates are written in the language."""
        if code not in LANGUAGES:
            return None
        self.lang = code
        self._say("")
        self.confirm_id = self.confirm_text = ""
        events = [self.close_review(), _admin(f"setLang({json.dumps(code)})")]
        if self.signed_in:
            events += [self.load(), self.load_circles()]
        return events

    # -- the month's list -------------------------------------------------------------------

    def load(self):
        call = f"list({self.year}, {self.month}, {json.dumps(self.lang)})"
        return _admin(call, CalendarAdminState.after_list)

    def load_circles(self):
        """Runs when the circle <select> appears, so the script never fills it before it exists."""
        everyone = json.dumps(TEXTS[self.lang]["everyone"], ensure_ascii=False)
        return _admin(f"circles({everyone})")

    def previous(self):
        self.year, self.month = step(self.year, self.month, -1)
        self.rows, self.heading = [], ""
        return self.load()

    def next_month(self):
        self.year, self.month = step(self.year, self.month, 1)
        self.rows, self.heading = [], ""
        return self.load()

    def after_list(self, raw: str):
        data = _decode(raw)
        asked = (data.get("year"), data.get("month"))
        if None not in asked and asked != (self.year, self.month):
            return None
        if not data.get("ok"):
            self._refused(data)
            if data.get("status") == 401:
                self._forget()  # a wrong token is forgotten, so a reload does not look signed in
                return _admin("signOut()")
            return None
        t = TEXTS[self.lang]
        self.heading = str(data.get("title") or "")
        self.rows = [
            {
                **item,
                "state_text": t[f"state_{item['state']}"].format(when=item["due"]),
                "badge": _STATE_BG[item["state"]],
            }
            for item in data.get("items") or []
            if item.get("state") in _STATES
        ]
        return None

    # -- the form ---------------------------------------------------------------------------

    def _edit(self, event_id: str):
        self.editing_id, self.confirm_id, self.confirm_text = event_id, "", ""
        self._say("")
        return [self.close_review(), _admin(f"fill({json.dumps(event_id)})")]

    def ask_edit(self, event_id: str):
        row = next((r for r in self.rows if r["id"] == event_id), None)
        if row is None or not row.get("editable"):
            return None
        if not row.get("published"):
            return self._edit(event_id)
        self.confirm_id = event_id
        self.confirm_text = TEXTS[self.lang]["edit_warn"].format(title=row["title"])
        return None

    def confirm_edit(self):
        return self._edit(self.confirm_id) if self.confirm_id else None

    def dismiss_confirm(self):
        self.confirm_id = self.confirm_text = ""

    def clear_form(self):
        self.editing_id = self.confirm_id = self.confirm_text = ""
        return _admin("clear()")

    def save(self):
        call = f"save({json.dumps(self.editing_id or None)})"
        return _admin(call, CalendarAdminState.after_save)

    def after_save(self, raw: str):
        data = _decode(raw)
        if not data.get("ok"):
            self._refused(data)
            return None
        self.editing_id = ""
        self._say("n_saved")
        day = str(data.get("date") or "")
        if len(day) == 10:
            self.year, self.month = int(day[:4]), int(day[5:7])
        return [self.load(), self.check(str(data.get("id") or ""))]

    # -- listening and publishing -----------------------------------------------------------

    def check(self, event_id: str):
        call = f"review({json.dumps(event_id)}, {json.dumps(self.lang)})"
        return _admin(call, CalendarAdminState.after_review)

    def review_again(self, _now: str = ""):
        return self.check(self.review_id) if self.review_id else None

    def close_review(self):
        self.review_id = self.review_title = self.missing_text = self.send_note = ""
        self.review_rows, self._missing = [], []
        self.making = self.tick = self.publish_ready = False
        return _admin("hush()")

    def after_review(self, raw: str):
        data = _decode(raw)
        if not data.get("ok"):
            self._refused(data)
            return None
        t = TEXTS[self.lang]
        missing = [code for code in data.get("missing") or [] if code in SPOKEN]
        if data.get("id") != self.review_id or missing != self._missing:
            self.tick = False  # a tick was for what was then on the screen
        self.review_id, self.review_title = str(data["id"]), str(data.get("title") or "")
        self._missing = missing
        heard = data.get("heard") or []
        self.review_rows = [
            {
                **row,
                "name": t[f"name_{row['language']}"],
                "heard": row["language"] in heard,
                "note": t["text_only"] if row["language"] == "en" else t["no_audio"],
            }
            for row in data.get("languages") or []
        ]
        self.making = any(row.get("making") for row in self.review_rows)
        names = ", ".join(t[f"name_{code}"] for code in missing)
        self.missing_text = t["missing_named"].format(languages=names) if missing else ""
        self.send_note = (
            t["send_on"].format(when=data.get("due", ""))
            if data.get("will_send")
            else t["wont_send"]
        )
        self._update_ready()
        return None

    def _update_ready(self) -> None:
        all_heard = all(row["heard"] for row in self.review_rows if row["has_audio"])
        ticked = self.tick or not self._missing
        self.publish_ready = bool(self.review_id) and not self.making and all_heard and ticked

    def heard_tick(self, _now: str = ""):
        return _admin("heard()", CalendarAdminState.after_heard)

    def after_heard(self, raw: str):
        data = _decode(raw)
        if not self.review_id or data.get("id") != self.review_id:
            return
        heard = data.get("heard") or []
        self.review_rows = [{**r, "heard": r["language"] in heard} for r in self.review_rows]
        self._update_ready()

    def set_tick(self, ticked: bool):
        self.tick = bool(ticked)
        self._update_ready()

    def publish(self):
        if not self.publish_ready:
            return None
        call = f"publish({json.dumps(self.review_id)}, {json.dumps(self.tick)})"
        return _admin(call, CalendarAdminState.after_publish)

    def after_publish(self, raw: str):
        data = _decode(raw)
        if data.get("ok"):
            self.close_review()
            self._say("n_published")
            return self.load()
        self._refused(data)
        stale = data.get("detail") in ("changed", "still_making", "needs_tick")
        return self.check(self.review_id) if stale and self.review_id else None


# ---------------------------------------------------------------------------------------------
# The screen
# ---------------------------------------------------------------------------------------------

S = CalendarAdminState
_TEXT = "1.25rem"


def tr(key: str):
    """A sentence in the language in use, switched in the browser."""
    return rx.match(S.lang, ("te", TEXTS["te"][key]), ("hi", TEXTS["hi"][key]), TEXTS["en"][key])


def _button(label, kind: str = "primary", **props) -> rx.Component:
    look = {
        "primary": (COLOR["primary"], COLOR["white"], "transparent"),
        "go": (COLOR["green"], COLOR["white"], "transparent"),
        "quiet": ("transparent", COLOR["ink"], COLOR["ink"]),
    }[kind]
    style = {
        "min_height": "64px",
        "height": "auto",
        "padding": "8px 20px",
        "font_size": _TEXT,
        "font_weight": "700",
        "line_height": "1.4",
        "max_width": "100%",
        "flex_shrink": "1",
        "white_space": "normal",
        "border_radius": "14px",
        "cursor": "pointer",
        "background": look[0],
        "color": look[1],
        "border": f"2px solid {look[2]}",
    }
    style.update(props.pop("style", {}))
    return rx.button(label, type="button", style=style, **props)


def _words(value, **style) -> rx.Component:
    return rx.text(
        value,
        style={
            "font_size": _TEXT,
            "line_height": "1.45",
            "overflow_wrap": "anywhere",
            "width": "100%",
            **style,
        },
    )


def _title(value) -> rx.Component:
    return rx.heading(
        value, as_="h2", style={"font_size": "1.6rem", "line_height": "1.4", "margin": "0"}
    )


def _card(*children, **props) -> rx.Component:
    return rx.vstack(
        *children,
        spacing="3",
        width="100%",
        align="start",
        style={
            "padding": "16px",
            "box_sizing": "border-box",
            "background": COLOR["card"],
            "border": f"2px solid {COLOR['border']}",
            "border_radius": "20px",
        },
        **props,
    )


_FIELD = {
    "min_height": "60px",
    "font_size": _TEXT,
    "font_family": "inherit",
    "padding": "8px 12px",
    "border_radius": "12px",
    "border": f"2px solid {COLOR['ink']}",
    "background": COLOR["white"],
    "color": COLOR["ink"],
    "width": "100%",
    "min_width": "0",
    "box_sizing": "border-box",
}


def _labelled(ident: str, label, control: rx.Component, *more) -> rx.Component:
    return rx.vstack(
        rx.el.label(label, html_for=ident, style={"font_size": _TEXT, "font_weight": "700"}),
        control,
        *more,
        spacing="1",
        width="100%",
        align="start",
    )


def _input(ident: str, label, **props) -> rx.Component:
    """An uncontrolled field, read by id in the browser: nothing typed here reaches State."""
    return _labelled(ident, label, rx.el.input(id=ident, style=_FIELD, **props))


def _banner() -> rx.Component:
    def shown(bg: str, ink: str) -> rx.Component:
        return rx.box(
            S.notice,
            role="status",
            aria_live="polite",
            style={
                "width": "100%",
                "box_sizing": "border-box",
                "padding": "16px",
                "border_radius": "14px",
                "font_size": _TEXT,
                "font_weight": "700",
                "background": bg,
                "color": ink,
                "border": f"2px solid {ink}",
            },
        )

    return rx.cond(
        S.notice != "",
        rx.cond(
            S.notice_is_error,
            shown(COLOR["warn_bg"], COLOR["warn_ink"]),
            shown(COLOR["gold"], COLOR["ink"]),
        ),
        rx.fragment(),
    )


def _sign_in() -> rx.Component:
    return _card(
        _title(tr("sign_in_title")),
        _words(tr("sign_in_body")),
        _input(
            "cal-token",
            tr("token_label"),
            type="password",
            auto_complete="off",
            spell_check=False,
        ),
        _button(tr("use_token"), on_click=S.sign_in),
    )


def _due_choice(ident: str, label, default: bool) -> rx.Component:
    return rx.el.label(
        rx.el.input(
            type="radio",
            name="cal-due-choice",
            id=ident,
            default_checked=default,
            style={"width": "28px", "height": "28px", "flex": "none"},
        ),
        rx.el.span(label),
        style={
            "display": "flex",
            "gap": "12px",
            "align_items": "center",
            "min_height": "48px",
            "font_size": _TEXT,
        },
    )


def _form() -> rx.Component:
    return _card(
        _title(rx.cond(S.editing_id != "", tr("form_edit"), tr("form_new"))),
        _input("cal-date", tr("l_date"), type="date"),
        _input("cal-time", tr("l_time"), type="time"),
        _input("cal-place", tr("l_place"), type="text", max_length=120),
        _labelled(
            "cal-circle",
            tr("l_circle"),
            rx.el.select(id="cal-circle", style=_FIELD, on_mount=S.load_circles),
        ),
        _words(tr("titles_help"), color=COLOR["muted"]),
        _input("cal-title-en", tr("l_title_en"), type="text", max_length=120),
        _input("cal-title-te", tr("l_title_te"), type="text", max_length=120, lang="te"),
        _input("cal-title-hi", tr("l_title_hi"), type="text", max_length=120, lang="hi"),
        _labelled(
            "cal-sentence",
            tr("l_sentence"),
            rx.el.textarea(
                id="cal-sentence", rows="3", max_length=300, style={**_FIELD, "resize": "vertical"}
            ),
            _words(tr("sentence_help"), color=COLOR["muted"]),
        ),
        _words(tr("l_when"), font_weight="700"),
        _due_choice("cal-due-default", tr("when_default"), True),
        _due_choice("cal-due-other", tr("when_other"), False),
        rx.el.input(id="cal-due", type="datetime-local", aria_label=tr("when_other"), style=_FIELD),
        _button(
            rx.cond(S.editing_id != "", tr("save_change"), tr("save")),
            on_click=S.save,
            style={"width": "100%"},
        ),
        rx.cond(
            S.editing_id != "",
            _button(tr("stop_editing"), "quiet", on_click=S.clear_form),
            rx.fragment(),
        ),
        id="cal-form",
    )


def _hear(code: str) -> rx.Component:
    """The browser's own click: sound starts only if asked during the tap."""
    return _button(
        tr("play"),
        custom_attrs={"onClick": rx.Var(f"() => window.satsandeshCalendar.admin.hear('{code}')")},
    )


def _review_row(row) -> rx.Component:
    return rx.vstack(
        _words(row["name"], font_weight="800", color=COLOR["primary"]),
        _words(row["title"], font_weight="700"),
        _words(row["text"]),
        rx.cond(
            row["has_audio"],
            rx.hstack(
                rx.cond(row["language"] == "te", _hear("te"), _hear("hi")),
                rx.cond(
                    row["heard"],
                    rx.text(
                        tr("heard"),
                        style={
                            "font_size": _TEXT,
                            "font_weight": "800",
                            "color": COLOR["green"],
                        },
                    ),
                    rx.fragment(),
                ),
                spacing="3",
                align="center",
                wrap="wrap",
            ),
            rx.cond(
                row["making"],
                rx.fragment(),
                _words(row["note"], color=COLOR["muted"]),
            ),
        ),
        spacing="1",
        width="100%",
        align="start",
        style={"padding_bottom": "12px", "border_bottom": f"2px solid {COLOR['border']}"},
    )


def _review() -> rx.Component:
    return _card(
        _title(tr("review_title")),
        _words(S.review_title, font_weight="800"),
        rx.foreach(S.review_rows, _review_row),
        _words(S.send_note),
        rx.cond(
            S.making,
            rx.vstack(
                _words(tr("making"), font_weight="700"),
                rx.moment(interval=5000, on_change=S.review_again, style={"display": "none"}),
                width="100%",
            ),
            rx.cond(
                S.missing_text != "",
                rx.vstack(
                    _words(S.missing_text, font_weight="800", color=COLOR["warn_ink"]),
                    rx.el.label(
                        rx.el.input(
                            type="checkbox",
                            id="cal-accept-missing",
                            checked=S.tick,
                            on_change=S.set_tick,
                            style={"width": "32px", "height": "32px", "flex": "none"},
                        ),
                        rx.el.span(tr("tick_label")),
                        style={
                            "display": "flex",
                            "gap": "12px",
                            "align_items": "center",
                            "font_size": _TEXT,
                        },
                    ),
                    spacing="2",
                    width="100%",
                ),
                rx.fragment(),
            ),
        ),
        rx.cond(
            S.publish_ready,
            rx.fragment(),
            rx.fragment(
                _words(tr("publish_hint"), color=COLOR["muted"]),
                rx.moment(interval=1000, on_change=S.heard_tick, style={"display": "none"}),
            ),
        ),
        _button(
            tr("publish"),
            "go",
            on_click=S.publish,
            disabled=rx.cond(S.publish_ready, False, True),
            style={"width": "100%", "opacity": rx.cond(S.publish_ready, "1", "0.45")},
        ),
        _button(tr("close"), "quiet", on_click=S.close_review),
        id="cal-review",
        on_mount=rx.call_script(
            "var el = document.getElementById('cal-review'); if (el) el.scrollIntoView()"
        ),
    )


def _row(item) -> rx.Component:
    return rx.vstack(
        _words(item["when"], font_weight="800"),
        _words(item["title"], font_weight="800"),
        rx.text(
            item["state_text"],
            style={
                "display": "inline-block",
                "padding": "6px 14px",
                "border_radius": "14px",
                "font_size": "1.1rem",
                "font_weight": "800",
                "color": COLOR["white"],
                "background": item["badge"],
            },
        ),
        rx.cond(
            item["editable"],
            rx.hstack(
                _button(tr("listen_publish"), on_click=S.check(item["id"])),
                _button(tr("change"), "quiet", on_click=S.ask_edit(item["id"])),
                spacing="3",
                wrap="wrap",
            ),
            rx.fragment(),
        ),
        rx.cond(
            S.confirm_id == item["id"],
            rx.vstack(
                _words(S.confirm_text, font_weight="700"),
                _button(tr("confirm_yes"), on_click=S.confirm_edit),
                _button(tr("confirm_no"), "quiet", on_click=S.dismiss_confirm),
                spacing="2",
                width="100%",
                align="start",
                style={
                    "padding": "12px",
                    "border_radius": "14px",
                    "background": COLOR["warn_bg"],
                    "color": COLOR["warn_ink"],
                },
            ),
            rx.fragment(),
        ),
        spacing="2",
        width="100%",
        align="start",
        style={"padding_bottom": "16px", "border_bottom": f"2px solid {COLOR['border']}"},
    )


def _list() -> rx.Component:
    return _card(
        _title(S.heading),
        rx.hstack(
            _button(tr("previous"), "quiet", on_click=S.previous),
            _button(tr("next"), "quiet", on_click=S.next_month),
            spacing="3",
            wrap="wrap",
        ),
        rx.cond(
            S.rows.length() > 0,
            rx.vstack(rx.foreach(S.rows, _row), spacing="4", width="100%"),
            _words(tr("none_month"), color=COLOR["muted"]),
        ),
    )


def _language_switch() -> rx.Component:
    def choice(code: str) -> rx.Component:
        chosen = S.lang == code
        return _button(
            NATIVE_NAMES[code],
            on_click=S.set_lang(code),
            aria_pressed=rx.cond(chosen, "true", "false"),
            custom_attrs={"lang": code},
            style={
                "background": rx.cond(chosen, COLOR["primary"], "transparent"),
                "color": rx.cond(chosen, COLOR["white"], COLOR["ink"]),
            },
        )

    return rx.hstack(
        *[choice(code) for code in LANGUAGES],
        spacing="2",
        wrap="wrap",
        role="group",
        aria_label="Language / భాష / भाषा",
    )


def page() -> rx.Component:
    return rx.box(
        rx.script(src="/calendar.js"),
        rx.el.div(id="calendar-config", custom_attrs={"data-gateway": GATEWAY_PUBLIC_URL}),
        rx.vstack(
            rx.heading(
                tr("title"),
                as_="h1",
                style={"font_size": "2rem", "line_height": "1.4", "margin": "0"},
            ),
            _language_switch(),
            _banner(),
            rx.cond(
                S.signed_in,
                rx.vstack(
                    rx.cond(S.review_id != "", _review(), rx.fragment()),
                    _form(),
                    _list(),
                    _button(tr("sign_out"), "quiet", on_click=S.sign_out),
                    spacing="4",
                    width="100%",
                ),
                _sign_in(),
            ),
            spacing="4",
            width="100%",
            style={"max_width": "720px", "margin": "0 auto", "padding": "20px 12px 128px"},
        ),
        on_mount=S.boot,
        on_unmount=rx.call_script(
            "window.satsandeshCalendar && window.satsandeshCalendar.admin.hush()"
        ),
        custom_attrs={"lang": S.lang},
        style={
            "min_height": "100vh",
            "background": COLOR["canvas"],
            "color": COLOR["ink"],
        },
    )

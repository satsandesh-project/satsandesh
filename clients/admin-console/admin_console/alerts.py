"""Alerts (`/alerts`), their history (`/alerts/history`) and a test alert (`/alerts/test`).

The console has no mail or push settings. It reads what the monitor recorded and writes
only requests (acknowledge, snooze, send a test) that the monitor picks up.
"""

from __future__ import annotations

import dataclasses
import os
import sqlite3
import time
from pathlib import Path

import reflex as rx
from alerting.actions import Actions
from alerting.contacts import Contacts
from alerting.store import Store

from admin_console import health_tiles, incidents
from admin_console.org import ui
from admin_console.org.ui import COLOR
from admin_console.signin import session

ALERTS_ROUTE = "/alerts"
HISTORY_ROUTE = "/alerts/history"
TEST_ROUTE = "/alerts/test"
SNOOZES = [(60, "Snooze 1 hour"), (8 * 60, "Snooze 8 hours"), (24 * 60, "Snooze 1 day")]
TEST_EVERY = 60  # seconds between test alerts
NOTHING_SET_UP = "Nothing is set up to send alerts by. Add the settings to the monitor first."


def folder() -> Path | None:
    value = os.environ.get("CONSOLE_MONITOR_STATE_DIR", "")
    return Path(value) if value else None


def me(state: rx.State) -> str:
    found = session.sessions.get(state.router.session.client_token)
    return found.name if found else incidents.SHARED_AUTHOR


def _monitor() -> Store | None:
    where = folder()
    if where is None or not (where / "monitor.db").exists():
        return None
    return Store(where / "monitor.db", read_only=True)


def _actions() -> Actions:
    return Actions(folder() / "actions.db")


def _open() -> list[dict]:
    try:
        store = _monitor()
        return [i for i in store.incidents() if i["ended"] is None] if store else []
    except sqlite3.Error:
        return []


def _key(rule: str, started: float) -> str:
    return f"{rule}|{started!r}"


@dataclasses.dataclass
class Row:
    key: str
    title: str
    word: str
    color: str
    message: str
    advice: str
    since: str
    answer: str


def _answers() -> dict[str, str]:
    """The latest answer to each alert, in words."""
    found: dict[str, str] = {}
    now = time.time()
    for a in reversed(_actions().history(limit=1000)):
        key = _key(a["rule"], a["started"])
        if a["kind"] == "ack":
            found[key] = f"Acknowledged by {a['who']}, {incidents._when(a['at'])}."
        elif a["kind"] == "snooze" and a["until"] > now:
            found[key] = f"Snoozed until {incidents._when(a['until'])} by {a['who']}."
    return found


def _rows() -> list[Row]:
    answers = _answers() if folder() else {}
    rows = []
    # The serious first, and among equals the longest-standing.
    for i in sorted(_open(), key=lambda i: (i["severity"] != "critical", i["started"])):
        key = _key(i["rule"], i["started"])
        critical = i["severity"] == "critical"
        rows.append(
            Row(
                key=key,
                title=i["title"],
                word="Act now" if critical else "Watch",
                color=health_tiles.STATUS_COLOR["red" if critical else "amber"],
                message=i["message"],
                advice=i["advice"],
                since=incidents._when(i["started"]),
                answer=answers.get(key, "Nobody has answered yet."),
            )
        )
    return rows


class AlertsState(rx.State):
    rows: list[Row] = []
    quiet: bool = False  # said only when the monitor is reporting
    note: str = ""
    problem: str = ""
    error: str = ""

    def load(self) -> None:
        self.rows, self.quiet, self.note, self.problem = [], False, "", ""
        self.error = incidents._refusal()
        if not self.error:
            self._show()

    def _show(self) -> None:
        view = health_tiles.read(str(folder() or ""))
        self.note = view.note
        self.rows = _rows()
        self.quiet = not self.rows and not view.note

    def acknowledge(self, key: str) -> None:
        self._answer(key, None)

    def snooze(self, key: str, minutes: int) -> None:
        self._answer(key, minutes)

    def _answer(self, key: str, minutes: int | None) -> None:
        self.problem = ""
        self.error = incidents._refusal()
        if self.error:
            self.rows, self.quiet = [], False
            return
        # The key comes from the browser, so it must name an alert that is open now.
        found = next((i for i in _open() if _key(i["rule"], i["started"]) == key), None)
        if found is None:
            self.problem = "That alert is no longer open. Nothing was saved."
        else:
            try:
                if minutes is None:
                    _actions().ack(found["rule"], found["started"], me(self), time.time())
                else:
                    _actions().snooze(
                        found["rule"], found["started"], me(self), time.time(), int(minutes)
                    )
            except (ValueError, OSError, sqlite3.Error):
                self.problem = "That could not be saved."
        self._show()


KINDS = {"ack": "acknowledged", "snooze": "snoozed", "test": "asked for a test alert"}


def _sent(store: Store, limit: int = 100) -> list[str]:
    notices = {n["id"]: n for n in store.notices()}
    lines = []
    for s in store.sends(limit):
        notice = notices.get(s["notice_id"])
        title = notice["title"] if notice else "Test alert"
        kind = f" ({notice['kind']})" if notice else ""
        if not s["ok"]:
            result = f"failed: {s['error']}"
        else:
            result = f"sent, {s['error']}" if s["error"] else "sent"
        lines.append(f"{incidents._when(s['at'])}, {s['channel']}: {title}{kind}: {result}")
    return lines


class HistoryState(rx.State):
    sent: list[str] = []
    answers: list[str] = []
    changes: list[str] = []
    note: str = ""
    error: str = ""

    def load(self) -> None:
        self.sent, self.answers, self.changes, self.note = [], [], [], ""
        self.error = incidents._refusal()
        if self.error:
            return
        try:
            store = _monitor()
            if store is None:
                self.note = health_tiles.NO_MONITOR
                return
            self.sent = _sent(store)
            titles = {_key(i["rule"], i["started"]): i["title"] for i in store.incidents()}
            for a in _actions().history():
                about = titles.get(_key(a["rule"], a["started"]), a["rule"])
                line = f"{incidents._when(a['at'])}: {a['who']} {KINDS.get(a['kind'], a['kind'])}"
                self.answers.append(f"{line} {about}".rstrip())
            for e in reversed(Contacts(folder() / "contacts.db").events()[-100:]):
                when = incidents._when(e["at"])
                self.changes.append(f"{when}: {e['by']} {e['what']} {e['who']}")
        except sqlite3.Error:
            self.note = "The history could not be read."


class TestState(rx.State):
    can_send: bool = False
    message: str = ""
    error: str = ""

    def load(self) -> None:
        self.can_send, self.message = False, ""
        self.error = incidents._refusal()
        if self.error:
            return
        view = health_tiles.read(str(folder() or ""))
        if view.note:
            self.message = view.note
            return
        snapshot = _monitor().snapshot() or {}
        conditions = snapshot.get("conditions", [])
        self.can_send = any(c["check"].startswith("channel:") for c in conditions)
        if not self.can_send:
            self.message = NOTHING_SET_UP

    def send(self) -> None:
        self.load()
        if self.error or not self.can_send:
            return
        asked, now = _actions().test_asked(), time.time()
        if asked and now - asked < TEST_EVERY:
            self.message = "A test was just asked for. Wait a minute before the next one."
            return
        try:
            _actions().request_test(me(self), now)
        except (ValueError, OSError, sqlite3.Error):
            self.message = "The request could not be saved."
            return
        self.message = (
            "The monitor has been asked to send a test alert. It goes out within about "
            "half a minute. Then look in History to see that it arrived."
        )


# -- drawing --


def _links(current: str) -> rx.Component:
    pages = [("Open alerts", ALERTS_ROUTE), ("History", HISTORY_ROUTE), ("Test", TEST_ROUTE)]
    return rx.flex(
        *[
            rx.link(
                label,
                href=route,
                custom_attrs={"aria-current": "page"} if route == current else {},
                style={
                    "color": COLOR["green"],
                    "font_weight": "700" if route == current else "500",
                    "min_height": "48px",
                    "display": "flex",
                    "align_items": "center",
                },
            )
            for label, route in pages
        ],
        wrap="wrap",
        style={"gap": "24px", "margin_bottom": "8px"},
    )


def _page(current: str, title: str, hint: str, *children: rx.Component, on_load) -> rx.Component:
    return ui.page(
        ALERTS_ROUTE,
        rx.heading(title, size="7", as_="h1"),
        rx.text(hint, style={"color": COLOR["muted"]}),
        _links(current),
        *children,
        on_mount=on_load,
    )


def _said(message: rx.Var) -> rx.Component:
    """Always on the page, so that a screen reader hears what is put into it."""
    return rx.box(
        rx.cond(message != "", rx.text(message, weight="bold")),
        role="status",
        aria_live="polite",
    )


def _button(text: str, on_click, *, primary: bool = False, about=None) -> rx.Component:
    extra = {} if about is None else {"aria_label": text + ": " + about}
    return ui.big_button(text, on_click, primary=primary, **extra)


def _alert(row: rx.Var) -> rx.Component:
    return ui.card(
        rx.heading(row.title, size="4", as_="h2"),
        rx.text(row.word, " — since ", row.since, weight="bold"),
        rx.text(row.message),
        rx.cond(row.advice != "", rx.text("What to do: ", row.advice)),
        rx.text(row.answer, style={"color": COLOR["muted"]}),
        rx.flex(
            _button(
                "I am on it",
                AlertsState.acknowledge(row.key),
                primary=True,
                about=row.title.to(str),
            ),
            *[
                _button(label, AlertsState.snooze(row.key, minutes), about=row.title.to(str))
                for minutes, label in SNOOZES
            ],
            wrap="wrap",
            style={"gap": "10px", "margin_top": "10px"},
        ),
        border_left="10px solid",
        border_left_color=row.color,
        overflow_wrap="anywhere",
    )


def alerts_page() -> rx.Component:
    return _page(
        ALERTS_ROUTE,
        "Alerts",
        "What is wrong now. “I am on it” stops the reminders from going up to more people.",
        rx.cond(AlertsState.error != "", rx.text(AlertsState.error, role="alert")),
        rx.cond(AlertsState.note != "", rx.text(AlertsState.note, weight="bold")),
        _said(AlertsState.problem),
        rx.foreach(AlertsState.rows, _alert),
        rx.cond(AlertsState.quiet, rx.text("No alert is open.")),
        on_load=AlertsState.load,
    )


def _lines(title: str, lines: rx.Var, empty: str) -> rx.Component:
    return rx.box(
        rx.heading(title, size="5", as_="h2", style={"margin": "20px 0 8px"}),
        rx.cond(
            lines.length() > 0,
            rx.foreach(lines, lambda line: rx.text(line, style={"overflow_wrap": "anywhere"})),
            rx.text(empty),
        ),
    )


def history_page() -> rx.Component:
    return _page(
        HISTORY_ROUTE,
        "Alert history",
        "What was sent, and who answered. Newest first, India time. Nothing here can be changed.",
        rx.cond(HistoryState.error != "", rx.text(HistoryState.error, role="alert")),
        rx.cond(HistoryState.note != "", rx.text(HistoryState.note, weight="bold")),
        _lines("Sent", HistoryState.sent, "Nothing has been sent."),
        _lines("Answers", HistoryState.answers, "Nobody has answered an alert yet."),
        _lines("Changes to contacts", HistoryState.changes, "No change yet."),
        on_load=HistoryState.load,
    )


def test_page() -> rx.Component:
    return _page(
        TEST_ROUTE,
        "Send a test alert",
        "Sends a harmless message by every way that is set up, to everyone on the contacts "
        "list, even in their quiet hours.",
        rx.cond(TestState.error != "", rx.text(TestState.error, role="alert")),
        _said(TestState.message),
        rx.cond(TestState.can_send, _button("Send test alert", TestState.send, primary=True)),
        on_load=TestState.load,
    )

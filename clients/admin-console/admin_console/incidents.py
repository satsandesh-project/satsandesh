"""Incidents (`/incidents`) and Status (`/status`), both from the monitor's state file.

The monitor records incidents, so they are kept even when the console or gateway was down.
The console never writes to the monitor's file. Admins' notes are its own, in
`CONSOLE_STATE_DIR/incident-notes.db`, and can only be added: nothing edits or removes one.
"""

from __future__ import annotations

import dataclasses
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

import reflex as rx
from alerting.store import Store

from admin_console import health, health_tiles
from admin_console.audit import ZONE
from admin_console.health_tiles import STATUS_COLOR, duration
from admin_console.org import ui
from admin_console.org.source import SourceRefused
from admin_console.org.ui import COLOR
from admin_console.signin import session, settings
from admin_console.source import SourceError

INCIDENTS_ROUTE = "/incidents"
STATUS_ROUTE = "/status"
NOTE_LIMIT = 500
WEEK = 7 * 24 * 3600
SHARED_AUTHOR = "Shared console sign-in"

CHANGE_WORDS = {
    "healthy": "Healthy",
    "degraded": "Degraded",
    "down": "Down",
    "unknown": "Not known",
    "not_watched": "The monitor stopped watching",
}

_NOTES_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    rule TEXT NOT NULL, started REAL NOT NULL, at REAL NOT NULL,
    author TEXT NOT NULL, text TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS notes_no_update BEFORE UPDATE ON notes
BEGIN SELECT RAISE(ABORT, 'notes are never changed'); END;
CREATE TRIGGER IF NOT EXISTS notes_no_delete BEFORE DELETE ON notes
BEGIN SELECT RAISE(ABORT, 'notes are never removed'); END;
"""


def _notes_db() -> sqlite3.Connection:
    path = settings.accounts_file().parent / "incident-notes.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.executescript(_NOTES_SCHEMA)
    return db


def _when(at: float) -> str:
    local = datetime.fromtimestamp(at, ZONE)
    return f"{local.day} {local:%b, %H:%M}"


def _lasted(seconds: float) -> str:
    return duration(round(seconds))


@dataclasses.dataclass
class Row:
    key: str  # the rule and when it started: stays true if the monitor's file is rebuilt
    title: str
    word: str
    color: str
    message: str
    advice: str
    started: str
    ended: str
    duration: str
    open: bool
    note: str  # the monitor's own remark
    notes: list[str]  # admins'


def _rows(found: list[dict], notes: dict[str, list[str]], now: float) -> list[Row]:
    rows = []
    for i in found:
        key = f"{i['rule']}|{i['started']!r}"
        critical = i["severity"] == "critical"
        rows.append(
            Row(
                key=key,
                title=i["title"],
                word="Act now" if critical else "Watch",
                color=STATUS_COLOR["red" if critical else "amber"],
                message=i["message"],
                advice=i["advice"],
                started=_when(i["started"]),
                ended=_when(i["ended"]) if i["ended"] else "",
                duration=_lasted((i["ended"] or now) - i["started"]),
                open=i["ended"] is None,
                note=i["note"],
                notes=notes.get(key, []),
            )
        )
    return rows


def _read_notes() -> dict[str, list[str]]:
    notes: dict[str, list[str]] = {}
    with closing(_notes_db()) as db:
        query = "SELECT rule, started, at, author, text FROM notes ORDER BY rowid"
        for rule, started, at, author, text in db.execute(query):
            notes.setdefault(f"{rule}|{started!r}", []).append(f"{_when(at)}, {author}: {text}")
    return notes


@dataclasses.dataclass
class Record:
    view: health_tiles.View
    incidents: list[dict]
    changes: list[dict]


def _record() -> Record:
    """What the monitor says now, and what it has kept. History stays readable when it
    has stopped; `view.note` then says so."""
    folder = os.environ.get("CONSOLE_MONITOR_STATE_DIR", "")
    view = health_tiles.read(folder)
    path = Path(folder or ".") / "monitor.db"
    if not folder or not path.exists():
        return Record(view, [], [])
    try:
        store = Store(path, read_only=True)
        return Record(view, store.incidents(), store.changes())
    except sqlite3.Error:
        view.note = view.note or "No incident record yet: the monitor may need restarting."
        return Record(view, [], [])


def _refusal() -> str:
    """The same rule as the health page: someone the server turns away sees nothing. A server
    that does not answer is what these pages are for, so that lets them through."""
    try:
        health.load_metrics()
    except SourceRefused as exc:
        return f"Could not open this page — {exc}"
    except SourceError:
        pass
    return ""


class IncidentsState(rx.State):
    rows: list[Row] = []
    changes: list[str] = []
    note: str = ""
    problem: str = ""
    error: str = ""

    def load(self) -> None:
        self.rows, self.changes, self.note, self.problem = [], [], "", ""
        self.error = _refusal()
        if not self.error:
            self._show()

    def _show(self) -> None:
        record = _record()
        self.note = record.view.note
        self.rows = _rows(record.incidents, _read_notes(), time.time())
        self.changes = [
            f"{_when(c['at'])}: {CHANGE_WORDS.get(c['status'], c['status'])}"
            for c in record.changes
        ]

    def add_note(self, form_data: dict) -> None:
        self.problem = ""
        self.error = _refusal()
        if self.error:
            self.rows, self.changes = [], []
            return
        text = str(form_data.get("note", "")).strip()
        key = str(form_data.get("key", ""))
        # The key comes from the browser, so it must name an incident the monitor really has.
        found = next(
            (i for i in _record().incidents if f"{i['rule']}|{i['started']!r}" == key), None
        )
        if not text:
            self.problem = "Write the note first."
        elif len(text) > NOTE_LIMIT:
            self.problem = f"A note can be {NOTE_LIMIT} characters at most."
        elif found is None:
            self.problem = "That incident is no longer listed. Nothing was saved."
        else:
            me = session.sessions.get(self.router.session.client_token)
            author = me.name if me else SHARED_AUTHOR
            with closing(_notes_db()) as db, db:
                db.execute(
                    "INSERT INTO notes VALUES (?, ?, ?, ?, ?)",
                    (found["rule"], found["started"], time.time(), author, text),
                )
        self._show()


class StatusState(rx.State):
    verdict: str = ""
    color: str = ""
    wrong: list[Row] = []
    checked_at: str = ""
    week: str = ""
    note: str = ""
    error: str = ""

    def load(self) -> None:
        self.verdict, self.color, self.checked_at, self.week = "", "", "", ""
        self.wrong, self.note = [], ""
        self.error = _refusal()
        if self.error:
            return
        record = _record()
        self.note = record.view.note
        # Without a fresh reading nothing is "Healthy", whatever was last recorded.
        key = record.view.status if record.view.tiles else "unknown"
        self.verdict, color = health.BANNERS[key]
        if not record.view.tiles:
            self.verdict = "Not known"
        self.color = STATUS_COLOR[color]
        now = time.time()
        self.wrong = _rows([i for i in record.incidents if i["ended"] is None], {}, now)
        if record.view.evaluated_at:
            self.checked_at = f"Last checked {_when(record.view.evaluated_at)}, India time."
            count = sum(1 for i in record.incidents if (i["ended"] or now) >= now - WEEK)
            what = "problem" if count == 1 else "problems"
            self.week = f"{count} {what} in the last 7 days."


def _card(color: rx.Var, *children) -> rx.Component:
    return rx.box(
        *children,
        style={
            "background": COLOR["card"],
            "border": f"1px solid {COLOR['line']}",
            "border_left": "10px solid",
            "border_left_color": color,
            "border_radius": "16px",
            "padding": "16px",
            "margin_bottom": "12px",
            "overflow_wrap": "anywhere",
        },
    )


def _muted(*children) -> rx.Component:
    return rx.text(*children, style={"color": COLOR["muted"]})


def _incident(row: rx.Var) -> rx.Component:
    return _card(
        row.color,
        rx.heading(row.title, size="4", as_="h3"),
        rx.text(row.word, rx.cond(row.open, " — still happening", " — over"), weight="bold"),
        rx.text(row.message),
        rx.cond(
            row.open,
            _muted("Since ", row.started, " (", row.duration, ")."),
            _muted("From ", row.started, " to ", row.ended, " (", row.duration, ")."),
        ),
        rx.cond(row.note != "", _muted(row.note)),
        rx.foreach(row.notes.to(list[str]), lambda note: rx.text("Note — ", note)),
        rx.form(
            rx.el.input(type="hidden", name="key", value=row.key),
            rx.flex(
                rx.input(
                    name="note",
                    max_length=NOTE_LIMIT,
                    aria_label="Add a note to " + row.title.to(str) + ", " + row.started.to(str),
                    placeholder="What was done, what was seen",
                    style=ui.FIELD_STYLE | {"flex": "1 1 220px", "width": "auto"},
                ),
                rx.button("Add note", type="submit", style={"min_height": "56px"}),
                gap="2",
                wrap="wrap",
            ),
            on_submit=IncidentsState.add_note,
            reset_on_submit=True,
            style={"margin_top": "8px"},
        ),
    )


def incidents_page() -> rx.Component:
    return ui.page(
        INCIDENTS_ROUTE,
        rx.heading("Incidents", size="7", as_="h1"),
        _muted("What went wrong and when, newest first. Times are India time. Notes are kept."),
        rx.cond(IncidentsState.error != "", rx.text(IncidentsState.error, role="alert")),
        rx.cond(IncidentsState.note != "", rx.text(IncidentsState.note)),
        rx.box(
            rx.cond(IncidentsState.problem != "", rx.text(IncidentsState.problem, weight="bold")),
            role="status",
            aria_live="polite",
        ),
        rx.cond(
            IncidentsState.rows.length() > 0,
            rx.foreach(IncidentsState.rows, _incident),
            rx.cond(IncidentsState.error == "", rx.text("No incident is recorded.")),
        ),
        rx.heading("Changes of status", size="5", as_="h2", style={"margin": "20px 0 8px"}),
        rx.foreach(IncidentsState.changes, lambda line: rx.text(line)),
        on_mount=IncidentsState.load,
    )


def _wrong(row: rx.Var) -> rx.Component:
    return _card(
        row.color,
        rx.heading(row.title, size="5", as_="h3"),
        rx.text(row.message),
        _muted("Since ", row.started, " (", row.duration, ")."),
        rx.cond(row.note != "", _muted(row.note)),
        rx.cond(row.advice != "", rx.text("What to do: ", row.advice, weight="bold")),
    )


def status_page() -> rx.Component:
    from admin_console.alerts_device import device_card  # it is built from this module

    return ui.page(
        STATUS_ROUTE,
        rx.heading("Status", size="7", as_="h1"),
        rx.box(
            rx.cond(
                StatusState.verdict != "",
                rx.box(
                    rx.heading(StatusState.verdict, size="8", as_="p"),
                    style={
                        "background": StatusState.color,
                        "color": "white",
                        "padding": "28px 20px",
                        "border_radius": "16px",
                        "margin": "12px 0",
                    },
                ),
            ),
            role="status",
            aria_live="polite",
        ),
        rx.cond(StatusState.error != "", rx.text(StatusState.error, role="alert")),
        rx.cond(StatusState.note != "", rx.text(StatusState.note, weight="bold")),
        rx.foreach(StatusState.wrong, _wrong),
        rx.cond(
            (StatusState.verdict == "Healthy") & (StatusState.wrong.length() == 0),
            rx.text("Everything the monitor checks is working."),
        ),
        _muted(StatusState.checked_at),
        rx.cond(
            StatusState.week != "",
            rx.text(
                StatusState.week,
                " ",
                rx.link("See incidents", href=INCIDENTS_ROUTE, style={"color": COLOR["green"]}),
            ),
        ),
        rx.button(
            "Check again",
            on_click=StatusState.load,
            style={"min_height": "56px", "font_size": "18px", "margin_top": "8px"},
        ),
        device_card(),
        on_mount=StatusState.load,
    )

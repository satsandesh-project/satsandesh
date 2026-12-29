"""The Home page. Route `/`, for site admins (a moderator lands on the review queue).

One banner, what is wrong, what waits for a person, what happened today, and one search.
Nothing here is new data: it is the monitor, `GET /admin/metrics`, the audit log and the
lists the other pages show. The gateway has no search, so the lists are read and matched here.
"""

from __future__ import annotations

import dataclasses
import os
import unicodedata
from collections import Counter
from datetime import datetime

import reflex as rx

from admin_console import audit, health, health_tiles
from admin_console.health_tiles import STATUS_COLOR, duration
from admin_console.org import ui
from admin_console.org.context import get_source
from admin_console.org.source import MAX_ACTIONS, SourceRefused
from admin_console.org.ui import COLOR
from admin_console.source import SourceError

HOME_ROUTE = "/"
QUEUE_ROUTE = "/review"
PER_GROUP = 8
ACTIVITY_LIMIT = 500  # entries read to count today's; far more than a day of a pilot
RECENT = 5


@dataclasses.dataclass
class Alert:
    title: str
    message: str
    advice: str
    word: str
    color: str


@dataclasses.dataclass
class Item:
    title: str
    figure: str
    note: str
    href: str = ""


@dataclasses.dataclass
class Count:
    text: str
    count: int


@dataclasses.dataclass
class Hit:
    text: str
    detail: str
    href: str


@dataclasses.dataclass
class Group:
    name: str
    hits: list[Hit]
    more: str = ""


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def matches(query: str, texts: list[str]) -> bool:
    """Whether any text holds the query, however its letters or capitals were typed."""
    needle = _fold(query)
    return any(needle in _fold(text) for text in texts if text)


def _queue_source():
    # Imported when used: admin_console.py imports this module to register the page.
    from admin_console import admin_console

    return admin_console._source


def _members(query: str) -> list[Hit]:
    found = []
    for u in get_source().list_users():
        language = ui.language_name(u.preferred_language)
        if matches(query, [u.name, u.id, u.role.value, language]):
            found.append(Hit(u.name, f"{u.role.value}, {language}", f"/members/{u.id}"))
    return found


def _circles(query: str) -> list[Hit]:
    return [
        Hit(c.name, f"{c.member_count} members", "/circles")
        for c in get_source().list_circles()
        if matches(query, [c.name, c.id])
    ]


def _held(query: str) -> list[Hit]:
    return [
        Hit(i.original_text or i.pivot_text_en or "Voice note", i.author_display_name, QUEUE_ROUTE)
        for i in _queue_source().fetch_queue().items
        if matches(query, [i.original_text, i.pivot_text_en, i.author_display_name])
    ]


def _log_rows(limit: int) -> list[audit.AuditRow]:
    source = get_source()
    entries, _ = source.list_all_actions(limit)
    people = {u.id: u.name for u in source.list_users()}
    circles = {c.id: c.name for c in source.list_circles()}
    return [audit.to_row(e, people, circles) for e in entries]


def _log(query: str) -> list[Hit]:
    return [
        Hit(f"{r.what}: {r.target}", f"{r.who}, {r.when}", audit.AUDIT_ROUTE)
        for r in _log_rows(MAX_ACTIONS)
        if matches(query, [r.what, r.target, r.who, r.change])
    ]


# (heading, how a failure names it, finder)
SEARCHES = [
    ("Members", "members", _members),
    ("Circles", "circles", _circles),
    ("Held messages", "held messages", _held),
    ("Audit log", "the audit log", _log),
]


class HomeState(rx.State):
    status: str = ""
    status_color: str = ""
    status_note: str = ""
    alerts: list[Alert] = []
    attention: list[Item] = []
    activity: list[Count] = []
    recent: list[str] = []
    activity_note: str = ""
    groups: list[Group] = []
    search_note: str = ""
    error: str = ""

    def load(self) -> None:
        self.status, self.status_color, self.status_note, self.error = "", "", "", ""
        self.alerts, self.attention, self.activity, self.recent = [], [], [], []
        self.activity_note, self.groups, self.search_note = "", [], ""
        metrics, failure = {}, None
        try:
            metrics = {m.key: m for m in health.load_metrics().metrics}
        except SourceRefused as exc:
            self.error = f"Could not open the Home page — {exc}"
            return
        except SourceError as exc:
            failure = exc
        self._load_status(metrics, failure)
        self._load_attention(metrics)
        self._load_activity(metrics)

    def _load_status(self, metrics: dict, failure: Exception | None) -> None:
        view = health_tiles.read(os.environ.get("CONSOLE_MONITOR_STATE_DIR", ""))
        if view.tiles:
            verdict = view.status
            self.alerts = [
                Alert(t.title, t.meaning, t.advice, t.word, t.color)
                for t in view.tiles
                if t.word in ("Act now", "Watch")
            ]
        elif failure:
            self.status_note = f"Could not check the system — {failure} {view.note}"
            return
        else:
            bad = [m for m in metrics.values() if m.status in ("amber", "red")]
            verdict = "attention" if bad else "healthy"
            self.status_note = view.note
            self.alerts = [
                Alert(
                    health.TITLES[m.key],
                    ": ".join(health.describe(m)),
                    "",
                    health.STATUS_WORD[m.status],
                    STATUS_COLOR[m.status],
                )
                for m in bad
            ]
        self.status, color = health.BANNERS[verdict]
        self.status_color = STATUS_COLOR[color]

    def _load_attention(self, metrics: dict) -> None:
        unknown = "Could not be checked."
        held, failed = metrics.get("oldest_hold_seconds"), metrics.get("failed_jobs")
        waiting = Item("Messages waiting for a moderator", "—", unknown, QUEUE_ROUTE)
        if held is not None and held.sample is not None:
            waiting.figure = str(held.sample)
            waiting.note = "Nothing is waiting."
            if held.sample:
                waiting.note = f"The oldest has waited {duration(held.value or 0)}."
        jobs = Item("Tasks that failed", "—", unknown, health.HEALTH_ROUTE)
        if failed is not None and failed.value is not None:
            jobs.figure, jobs.note = f"{failed.value:g}", "Given up on in the last day."
        self.attention = [
            waiting,
            jobs,
            Item("Appeals due", "—", "Not shown yet: the Appeals page is not merged."),
            Item("Requests to erase data", "—", "Not shown yet: the server has no list of them."),
        ]

    def _load_activity(self, metrics: dict) -> None:
        try:
            rows = _log_rows(ACTIVITY_LIMIT)
        except SourceError as exc:
            self.activity_note = f"Could not read today's activity — {exc}"
            return
        today = datetime.now(audit.ZONE).date().isoformat()
        rows = [r for r in rows if r.day == today]
        self.activity = [Count(t, n) for t, n in Counter(r.what for r in rows).most_common()]
        self.recent = [
            f"{r.when.rsplit(', ', 1)[1]} {r.who}: {r.what.lower()} — {r.target}"
            for r in rows[:RECENT]
        ]
        checked = metrics.get("p90_latency_seconds")
        parts = [] if rows else ["No admin changes yet today."]
        if checked is not None and checked.sample is not None:
            parts.append(f"Messages checked in the last 24 hours: {checked.sample}.")
        self.activity_note = " ".join(parts)

    def search(self, form_data: dict) -> None:
        query = str(form_data.get("query", "")).strip()
        self.groups, self.search_note = [], ""
        if len(query) < 2:
            self.search_note = "Type at least two letters."
            return
        failed = []
        for name, spoken, find in SEARCHES:
            try:
                hits = find(query)
            except SourceError:
                failed.append(spoken)
                continue
            if hits:
                extra = len(hits) - PER_GROUP
                more = f"{extra} more. Narrow the search." if extra > 0 else ""
                self.groups.append(Group(name, hits[:PER_GROUP], more))
        if failed:
            self.search_note = f"Could not search {', '.join(failed)}."
        elif not self.groups:
            self.search_note = f"Nothing matches “{query}”."


def _box(*children, color="", **style) -> rx.Component:
    base = {
        "background": COLOR["card"],
        "border": f"1px solid {COLOR['line']}",
        "border_radius": "16px",
        "padding": "16px",
        "min_width": "0",
        "overflow_wrap": "anywhere",
    }
    if not isinstance(color, str) or color:
        base |= {"border_left": "10px solid", "border_left_color": color}
    return rx.box(*children, style=base | style)


def _grid(*children) -> rx.Component:
    return rx.box(
        *children,
        style={
            "display": "grid",
            "gap": "12px",
            "grid_template_columns": "repeat(auto-fit, minmax(min(260px, 100%), 1fr))",
        },
    )


def _alert(alert: rx.Var) -> rx.Component:
    return _box(
        rx.heading(alert.title, size="4", as_="h3"),
        rx.text(alert.word, weight="bold", style={"color": alert.color}),
        rx.text(alert.message),
        rx.cond(alert.advice != "", rx.text("What to do: ", alert.advice, weight="bold")),
        color=alert.color,
    )


def _item(item: rx.Var) -> rx.Component:
    return _box(
        rx.heading(item.title, size="4", as_="h3"),
        rx.text(item.figure, size="8", weight="bold"),
        rx.text(item.note, style={"color": COLOR["muted"]}),
        rx.cond(
            item.href != "",
            rx.link(
                "Open",
                href=item.href,
                aria_label="Open " + item.title.to(str),
                style={"display": "inline-block", "padding": "12px 0", "color": COLOR["green"]},
            ),
        ),
    )


def _hit(hit: rx.Var) -> rx.Component:
    return rx.el.li(
        rx.link(hit.text, href=hit.href, style={"color": COLOR["green"], "font_weight": "700"}),
        rx.text(hit.detail, style={"color": COLOR["muted"]}),
        style={"padding": "8px 0", "list_style": "none"},
    )


def _group(group: rx.Var) -> rx.Component:
    return _box(
        rx.heading(group.name, size="4", as_="h3"),
        rx.el.ul(rx.foreach(group.hits.to(list[Hit]), _hit), style={"padding": "0"}),
        rx.cond(group.more != "", rx.text(group.more)),
    )


def _section(title: str, *children) -> rx.Component:
    return rx.box(rx.heading(title, size="5", as_="h2", style={"margin": "20px 0 10px"}), *children)


def home_page() -> rx.Component:
    return ui.page(
        HOME_ROUTE,
        rx.heading("Home", size="7", as_="h1"),
        rx.box(
            rx.cond(
                HomeState.status != "",
                rx.box(
                    rx.heading(HomeState.status, size="6", as_="p"),
                    rx.link(
                        "See system health",
                        href=health.HEALTH_ROUTE,
                        style={"color": "white", "text_decoration": "underline"},
                    ),
                    style={
                        "background": HomeState.status_color,
                        "color": "white",
                        "padding": "20px",
                        "border_radius": "16px",
                    },
                ),
            ),
            role="status",
            aria_live="polite",
            style={"margin_top": "12px"},
        ),
        rx.cond(HomeState.error != "", rx.text(HomeState.error, role="alert", weight="bold")),
        rx.cond(HomeState.status_note != "", rx.text(HomeState.status_note)),
        _section(
            "Find",
            rx.form(
                rx.flex(
                    rx.input(
                        name="query",
                        aria_label="Search people, circles, held messages and the audit log",
                        placeholder="A name, a circle, some words",
                        style=ui.FIELD_STYLE | {"flex": "1 1 220px", "width": "auto"},
                    ),
                    rx.button("Search", type="submit", style={"min_height": "56px"}),
                    gap="2",
                    wrap="wrap",
                ),
                on_submit=HomeState.search,
            ),
            rx.box(
                rx.cond(HomeState.search_note != "", rx.text(HomeState.search_note)),
                role="status",
                aria_live="polite",
            ),
            _grid(rx.foreach(HomeState.groups, _group)),
        ),
        _section(
            "Open alerts",
            rx.cond(
                HomeState.alerts.length() > 0,
                _grid(rx.foreach(HomeState.alerts, _alert)),
                rx.cond(HomeState.status != "", rx.text("Nothing needs attention right now.")),
            ),
        ),
        _section("Waiting for you", _grid(rx.foreach(HomeState.attention, _item))),
        _section(
            "Today",
            rx.foreach(HomeState.activity, lambda a: rx.text(a.text, ": ", a.count, weight="bold")),
            rx.foreach(HomeState.recent, lambda line: rx.text(line)),
            rx.text(HomeState.activity_note, style={"color": COLOR["muted"]}),
        ),
        on_mount=HomeState.load,
    )

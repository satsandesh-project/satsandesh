"""The health dashboard. Route `/health`.

One banner (healthy or needs attention) and a card per figure. The gateway decides every
colour (GET /admin/metrics); this page only says it in plain words, so the colour is never
the only signal.
"""

from __future__ import annotations

import dataclasses
import os
from datetime import UTC, datetime

import reflex as rx

from admin_console import health_tiles
from admin_console.health_tiles import HEIGHT, STATUS_COLOR, WIDTH, Tile, duration
from admin_console.org import ui
from admin_console.org.context import get_source
from admin_console.org.source import GatewayOrgSource, SourceRefused
from admin_console.org.ui import COLOR
from admin_console.source import SourceError
from contracts.chat.metrics import Metric, MetricsOut

HEALTH_ROUTE = "/health"

STATUS_WORD = {"green": "Good", "amber": "Watch", "red": "Act now", "no_data": "Not enough data"}
TITLES = {
    "ai_readiness": "AI services",
    "queue_depth": "Work waiting",
    "p90_latency_seconds": "Time to check a message",
    "auto_allow_percent": "Let through without a person",
    "false_hold_percent": "Held by mistake",
    "oldest_hold_seconds": "Longest wait for a moderator",
    "moderation_enabled": "Moderation",
    "failed_jobs": "Tasks that failed",
}

# What the page shows with no gateway: every colour, so each can be seen.
FIXTURE = [
    Metric(key="ai_readiness", status="green", value=4, sample=4),
    Metric(key="queue_depth", status="green", value=2),
    Metric(key="p90_latency_seconds", status="amber", value=95, sample=40, window_hours=24),
    Metric(key="auto_allow_percent", status="green", value=93.5, sample=40, window_hours=24),
    Metric(key="false_hold_percent", status="no_data", sample=3, window_hours=720),
    Metric(key="oldest_hold_seconds", status="red", value=100_000, sample=2),
    Metric(key="moderation_enabled", status="green", value=1),
    Metric(key="failed_jobs", status="green", value=0, window_hours=24),
]


def load_metrics() -> MetricsOut:
    source = get_source()
    if isinstance(source, GatewayOrgSource):
        return source._get(MetricsOut, "/admin/metrics")
    return MetricsOut(generated_at=datetime.now(UTC), healthy=False, metrics=FIXTURE)


def describe(m: Metric) -> tuple[str, str]:
    """(the figure, what it means), both in plain words."""
    value, count = m.value, m.sample or 0
    percent = "—" if value is None else f"{value:g}%"
    if m.key == "ai_readiness":
        return f"{value:g} of {count} ready", "Services that check and translate messages."
    if m.key == "queue_depth":
        return f"{value:g}", "Tasks running or due now."
    if m.key == "p90_latency_seconds":
        text = "—" if value is None else duration(value)
        return text, f"9 in 10 messages were checked within this, over the last day ({count})."
    if m.key == "auto_allow_percent":
        return percent, f"Of {count} messages checked in the last day."
    if m.key == "false_hold_percent":
        return percent, f"Of {count} held messages a moderator decided in the last 30 days."
    if m.key == "oldest_hold_seconds":
        if not value and not count:
            return "Nothing waiting", "No message is held."
        return duration(value), "How long the oldest held message has waited."
    if m.key == "moderation_enabled":
        return ("On", "Messages are checked.") if value else ("Off", "Messages are not checked.")
    return f"{value:g}", "Given up on, from the last day."


@dataclasses.dataclass
class Card:
    title: str
    figure: str
    detail: str
    word: str
    color: str


class HealthState(rx.State):
    cards: list[Card] = []  # the gateway's figures, when there is no monitor to ask
    tiles: list[Tile] = []  # the monitor's, when there is
    verdict: str = ""  # "", "attention", or healthy / degraded / down / unknown
    checked_at: str = ""
    monitor_note: str = ""
    error: str = ""

    def load(self) -> None:
        out, failure = None, None
        try:
            out = load_metrics()
        except SourceRefused as exc:
            # Someone the server turns away sees nothing, from either place.
            self._clear(f"Could not check the system — {exc}")
            return
        except SourceError as exc:
            failure = exc

        view = health_tiles.read(os.environ.get("CONSOLE_MONITOR_STATE_DIR", ""))
        if view.tiles:  # the monitor has something to say even with the server down
            self._clear("")
            self.tiles, self.verdict = view.tiles, view.status
            self.checked_at = _checked(datetime.fromtimestamp(view.evaluated_at, UTC))
        elif failure:
            # Old figures would read as current ones.
            self._clear(f"Could not check the system — {failure}")
            self.monitor_note = view.note
        else:
            self._clear("")
            self.monitor_note = view.note
            self.verdict = "healthy" if out.healthy else "attention"
            self.checked_at = _checked(out.generated_at)
            self.cards = [
                Card(TITLES[m.key], *describe(m), STATUS_WORD[m.status], STATUS_COLOR[m.status])
                for m in out.metrics
            ]

    def _clear(self, error: str) -> None:
        self.cards, self.tiles = [], []
        self.verdict, self.checked_at, self.monitor_note = "", "", ""
        self.error = error


def _checked(at: datetime) -> str:
    return f"Checked at {at:%H:%M} UTC, {at:%d %b}."


# What the banner says for each verdict.
BANNERS = {
    "healthy": ("Healthy", "green"),
    "attention": ("Needs attention", "red"),
    "degraded": ("Degraded: something needs attention", "amber"),
    "down": ("Down: people cannot use the app", "red"),
    "unknown": ("Not known yet", "no_data"),
}


def _banner(text: str, color: str) -> rx.Component:
    return rx.box(
        rx.heading(text, size="7", as_="h2"),
        style={"background": color, "color": "white", "padding": "20px", "border_radius": "16px"},
    )


def _pill(word: rx.Var, color: rx.Var) -> rx.Component:
    return rx.box(
        word,
        style={
            "background": color,
            "color": "white",
            "display": "inline-block",
            "padding": "4px 14px",
            "border_radius": "999px",
            "font_weight": "700",
        },
    )


def _card_style(color: rx.Var) -> dict:
    return {
        "background": COLOR["card"],
        "border": f"1px solid {COLOR['line']}",
        "border_left": "10px solid",
        "border_left_color": color,
        "border_radius": "16px",
        "padding": "16px",
        "min_width": "0",
    }


def _card(card: rx.Var) -> rx.Component:
    return rx.box(
        rx.heading(card.title, size="4", as_="h3"),
        rx.text(card.figure, size="8", weight="bold"),
        _pill(card.word, card.color),
        rx.text(card.detail, style={"color": COLOR["muted"], "margin_top": "8px"}),
        style=_card_style(card.color),
    )


def _sparkline(tile: rx.Var) -> rx.Component:
    """The last 24 hours. Hidden from screen readers: the line of text under it says the same."""
    stroke = {"fill": "none", "vector_effect": "non-scaling-stroke", "stroke_linecap": "round"}
    return rx.el.svg(
        rx.el.path(d=tile.limit_line, stroke="#8A5A00", stroke_dasharray="4 4", **stroke),
        rx.el.path(d=tile.line, stroke=COLOR["ink"], stroke_width="2", **stroke),
        view_box=f"0 0 {WIDTH} {HEIGHT}",
        preserve_aspect_ratio="none",
        aria_hidden="true",
        style={"width": "100%", "height": f"{HEIGHT}px", "margin_top": "8px"},
    )


def _tile(tile: rx.Var) -> rx.Component:
    muted = {"color": COLOR["muted"]}
    return rx.box(
        rx.heading(tile.title, size="4", as_="h3"),
        rx.text(tile.figure, size="7", weight="bold"),
        _pill(tile.word, tile.color),
        rx.text(tile.meaning, style={"margin_top": "8px"}),
        rx.cond(
            tile.advice != "",
            rx.text("What to do: ", tile.advice, weight="bold", style={"margin_top": "8px"}),
        ),
        rx.cond(tile.line != "", _sparkline(tile)),
        rx.cond(tile.history != "", rx.text(tile.history, style=muted)),
        rx.cond(tile.limits != "", rx.text(tile.limits, style=muted)),
        style=_card_style(tile.color),
    )


def _grid(items: rx.Var, draw) -> rx.Component:
    return rx.box(
        rx.foreach(items, draw),
        style={
            "display": "grid",
            "gap": "12px",
            "grid_template_columns": "repeat(auto-fit, minmax(min(260px, 100%), 1fr))",
            "margin_bottom": "12px",
        },
    )


def health_page() -> rx.Component:
    return ui.page(
        HEALTH_ROUTE,
        rx.heading("System health", size="7", as_="h1"),
        rx.box(
            rx.cond(HealthState.error != "", _banner(HealthState.error, STATUS_COLOR["red"])),
            *[
                rx.cond(HealthState.verdict == key, _banner(text, STATUS_COLOR[color]))
                for key, (text, color) in BANNERS.items()
            ],
            role="status",
            aria_live="polite",
            style={"margin": "16px 0"},
        ),
        rx.text(HealthState.checked_at),
        rx.button(
            "Check again",
            on_click=HealthState.load,
            style={"min_height": "56px", "font_size": "18px", "margin": "8px 0 16px"},
        ),
        rx.cond(HealthState.monitor_note != "", rx.text(HealthState.monitor_note)),
        _grid(HealthState.tiles, _tile),
        _grid(HealthState.cards, _card),
        on_mount=HealthState.load,
    )

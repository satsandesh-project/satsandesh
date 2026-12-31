"""The health dashboard. Route `/health`.

One banner (healthy or needs attention) and a card per figure. The gateway decides every
colour (GET /admin/metrics); this page only says it in plain words, so the colour is never
the only signal.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import reflex as rx

from admin_console.org import ui
from admin_console.org.context import get_source
from admin_console.org.source import GatewayOrgSource
from admin_console.org.ui import COLOR
from admin_console.source import SourceError
from contracts.chat.metrics import Metric, MetricsOut

HEALTH_ROUTE = "/health"

# Darkened so that white text on each measures at least 4.5 : 1.
STATUS_COLOR = {"green": "#2F5D50", "amber": "#8A5A00", "red": "#A62B1F", "no_data": "#6E6047"}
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


def duration(seconds: float) -> str:
    if seconds < 120:
        return f"{seconds:g} seconds"
    if seconds < 2 * 3600:
        return f"{seconds / 60:.0f} minutes"
    if seconds < 48 * 3600:
        return f"{seconds / 3600:.0f} hours"
    return f"{seconds / 86400:.0f} days"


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
    cards: list[Card] = []
    verdict: str = ""  # "", "healthy" or "attention"
    checked_at: str = ""
    error: str = ""

    def load(self) -> None:
        try:
            out = load_metrics()
        except SourceError as exc:
            # Old figures would read as current ones.
            self.cards, self.verdict, self.checked_at = [], "", ""
            self.error = f"Could not check the system — {exc}"
            return
        self.error = ""
        self.verdict = "healthy" if out.healthy else "attention"
        self.checked_at = f"Checked at {out.generated_at:%H:%M} UTC, {out.generated_at:%d %b}."
        self.cards = [
            Card(TITLES[m.key], *describe(m), STATUS_WORD[m.status], STATUS_COLOR[m.status])
            for m in out.metrics
        ]


def _banner(text: str, color: str) -> rx.Component:
    return rx.box(
        rx.heading(text, size="7", as_="h2"),
        style={"background": color, "color": "white", "padding": "20px", "border_radius": "16px"},
    )


def _card(card: rx.Var) -> rx.Component:
    return rx.box(
        rx.heading(card.title, size="4", as_="h3"),
        rx.text(card.figure, size="8", weight="bold"),
        rx.box(
            card.word,
            style={
                "background": card.color,
                "color": "white",
                "display": "inline-block",
                "padding": "4px 14px",
                "border_radius": "999px",
                "font_weight": "700",
            },
        ),
        rx.text(card.detail, style={"color": COLOR["muted"], "margin_top": "8px"}),
        style={
            "background": COLOR["card"],
            "border": f"1px solid {COLOR['line']}",
            "border_left": "10px solid",
            "border_left_color": card.color,
            "border_radius": "16px",
            "padding": "16px",
        },
    )


def health_page() -> rx.Component:
    return ui.page(
        HEALTH_ROUTE,
        rx.heading("System health", size="7", as_="h1"),
        rx.box(
            rx.cond(HealthState.error != "", _banner(HealthState.error, STATUS_COLOR["red"])),
            rx.cond(HealthState.verdict == "healthy", _banner("Healthy", STATUS_COLOR["green"])),
            rx.cond(
                HealthState.verdict == "attention",
                _banner("Needs attention", STATUS_COLOR["red"]),
            ),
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
        rx.box(
            rx.foreach(HealthState.cards, _card),
            style={
                "display": "grid",
                "gap": "12px",
                "grid_template_columns": "repeat(auto-fit, minmax(260px, 1fr))",
            },
        ),
        on_mount=HealthState.load,
    )

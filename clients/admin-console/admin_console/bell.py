"""The bell in the header: how many alerts are open, and the one that cannot wait.

Reads the monitor's state file and the admins' answers. It never says "No alerts" unless the
monitor is reporting. Admins only: the guard would turn a moderator away from the page.
"""

from __future__ import annotations

import os
from pathlib import Path

import reflex as rx
from alerting.actions import Actions

from admin_console import incidents
from admin_console.org import ui
from admin_console.org.ui import COLOR

REFRESH_MS = 30_000
_TICK = (
    "window.__bellTimer = window.__bellTimer || setInterval("
    "() => document.getElementById('bell-refresh')?.click(), %d);" % REFRESH_MS
)


class BellState(rx.State):
    label: str = ""  # "" draws no bell
    urgent: str = ""  # the one thing to read out

    def load(self) -> None:
        self.label, self.urgent = "", ""
        folder = os.environ.get("CONSOLE_MONITOR_STATE_DIR", "")
        if not folder or incidents._refusal():
            return
        record = incidents._record()
        if not record.view.tiles:
            self.label, self.urgent = "Alerts: not known", record.view.note
            return
        answers = Actions(Path(folder) / "actions.db").read()
        unanswered = []
        found = [i for i in record.incidents if i["ended"] is None]
        for alert in found:
            answer = answers.get((alert["rule"], alert["started"]))
            answered = answer is not None and (
                answer.ack_at is not None or (answer.snooze_until or 0) > record.view.evaluated_at
            )
            if not answered:
                unanswered.append(alert)
        if not found:
            self.label = "No alerts"
            return
        self.label = f"{len(found)} alert{'s' if len(found) != 1 else ''}"
        if not unanswered:
            self.label += ", answered"
        serious = [a["title"] for a in unanswered if a["severity"] == "critical"]
        if serious:
            more = f" (and {len(serious) - 1} more)" if len(serious) > 1 else ""
            self.urgent = f"Act now: {serious[0]}{more}"


def _bell() -> rx.Component:
    return rx.box(
        rx.cond(
            BellState.label != "",
            rx.link(
                rx.icon("bell", size=20, aria_hidden="true"),
                rx.el.span(BellState.label, style={"white_space": "nowrap"}),
                # Read out when it appears. The page keeps its one polite region for messages.
                rx.cond(BellState.urgent != "", rx.el.span(BellState.urgent, role="alert")),
                href=incidents.INCIDENTS_ROUTE,
                style={
                    "display": "flex",
                    "align_items": "center",
                    "flex_wrap": "wrap",
                    "gap": "6px",
                    "min_height": "48px",
                    "padding": "4px 12px",
                    "border_radius": "12px",
                    "font_weight": "700",
                    "text_decoration": "none",
                    "color": rx.cond(BellState.urgent != "", "white", COLOR["green"]),
                    "background": rx.cond(BellState.urgent != "", "#A62B1F", COLOR["green_tint"]),
                },
            ),
        ),
        # Pressed by a timer, so an open page hears of a new alert.
        rx.el.button(
            id="bell-refresh",
            on_click=BellState.load,
            tab_index=-1,
            aria_hidden="true",
            style={"display": "none"},
        ),
        rx.script(_TICK),
        on_mount=BellState.load,
    )


def bell() -> rx.Component:
    return ui._for_admins(_bell(), [incidents.INCIDENTS_ROUTE])

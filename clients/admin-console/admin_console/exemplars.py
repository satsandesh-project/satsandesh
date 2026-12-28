"""The Examples page (`/examples`): the phrases moderators have told the filter not to hold,
and the way to switch one off. Data from `/console/exemplars` (contracts/chat/exemplars.py).

Switching off asks twice and cannot be undone here: to use a phrase again, add it again from
a held message.
"""

from __future__ import annotations

import dataclasses
import uuid

import reflex as rx

from admin_console.org import ui
from admin_console.source import SourceError

ROUTE = "/examples"
TITLE = "SatSandesh — Examples"
KINDS = {"A_DEVOTIONAL": "Devotional", "B_ORGANIZATIONAL": "Organisational"}


def _source():
    # The queue page's source, so both pages see the same data (imported late: it imports us).
    from admin_console import admin_console

    return admin_console._source


@dataclasses.dataclass
class ExampleRow:
    id: str
    text: str
    kind: str
    added: str
    active: bool


class ExamplesState(rx.State):
    rows: list[ExampleRow] = []
    asking_id: str = ""
    loaded: bool = False
    banner: str = ""
    banner_is_error: bool = False

    def open_page(self) -> None:
        self.banner, self.banner_is_error, self.asking_id = "", False, ""
        self.load()

    def load(self) -> None:
        try:
            items = _source().list_exemplars().items
        except SourceError as exc:
            self.banner, self.banner_is_error = f"Could not load the examples — {exc}", True
            return
        self.loaded = True
        # Those in use first; within each group the newest first, as they arrive.
        self.rows = [
            ExampleRow(
                id=str(e.id),
                text=e.text,
                kind=KINDS[e.label],
                added=e.created_at.strftime("%d %b %Y"),
                active=e.active,
            )
            for e in sorted(items, key=lambda e: not e.active)
        ]

    def ask(self, exemplar_id: str) -> None:
        self.asking_id = exemplar_id

    def cancel(self) -> None:
        self.asking_id = ""

    def switch_off(self) -> None:
        if not self.asking_id:
            return
        try:
            _source().deactivate_exemplar(uuid.UUID(self.asking_id))
        except SourceError as exc:
            self.banner, self.banner_is_error = f"Not switched off — {exc}", True
            return
        self.asking_id = ""
        self.banner = "Switched off. The filter may hold that phrase again."
        self.banner_is_error = False
        self.load()


def _row(row: ExampleRow) -> rx.Component:
    return ui.card(
        rx.text(row.text, style={"font_size": "20px", "overflow_wrap": "anywhere"}),
        rx.text(
            f"{row.kind} · added {row.added}",
            style={"color": ui.COLOR["muted"], "margin": "8px 0 12px"},
        ),
        rx.cond(
            row.active,
            rx.cond(
                ExamplesState.asking_id == row.id,
                rx.box(
                    rx.text(
                        "Stop using this? The filter may hold it again.",
                        style={"font_weight": "700", "margin_bottom": "10px"},
                    ),
                    rx.flex(
                        ui.big_button("Yes, stop using it", ExamplesState.switch_off),
                        ui.big_button("Keep it", ExamplesState.cancel, primary=False),
                        style={"gap": "12px"},
                        wrap="wrap",
                    ),
                ),
                ui.big_button("Stop using this", ExamplesState.ask(row.id), primary=False),
            ),
            ui.pill("Switched off"),
        ),
    )


def examples_page() -> rx.Component:
    return ui.page(
        ROUTE,
        ui.heading(
            "Examples",
            "Phrases the filter has been told not to hold. Add one from a held message "
            "in the review queue.",
        ),
        ui.banner(ExamplesState.banner, ExamplesState.banner_is_error),
        rx.cond(
            ExamplesState.loaded & (ExamplesState.rows.length() == 0),
            rx.text("No examples yet."),
            rx.fragment(),
        ),
        rx.foreach(ExamplesState.rows, _row),
        on_mount=ExamplesState.open_page,
    )

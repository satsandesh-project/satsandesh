"""The Appeals page. Route `/appeals`.

A sender whose message was held or blocked may ask a person to look again, once, inside 72 hours.
Each open appeal is a card: who, how long the original is still kept, what the message said (the
original and the English the classifier read, side by side, as in the review queue), why it was held
or blocked, and the sender's own reason. Choose one, optionally write a note, then **Send the
message** (overturn: it goes out) or **Keep it held or blocked** (uphold). The sender is told either
way, in their own language, by the gateway; the note stays here and is never shown to them.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from datetime import UTC, datetime, timedelta, timezone

import reflex as rx

from admin_console.appeals.source import get_source, time_left
from admin_console.org import ui
from admin_console.org.ui import COLOR
from admin_console.source import ReviewConflict, SourceError

APPEALS_ROUTE = "/appeals"
IST = timezone(timedelta(hours=5, minutes=30), "IST")
PHONE = ui.PHONE


@dataclasses.dataclass
class AppealRow:
    id: str
    appellant: str
    appeal_reason: str
    asked_at: str
    kind: str  # "Blocked" or "Held"
    why: str  # the classifier's reason, for moderators
    original: str
    original_language: str
    is_voice: bool
    transcript: str
    pivot: str
    has_pivot: bool
    left: str
    urgent: bool


def _to_row(item) -> AppealRow:
    message, appeal, event = item.message, item.appeal, item.message.latest_event
    left, urgent = time_left(item.quarantine_until)
    if item.quarantine_until <= datetime.now(UTC):
        # Every appeal here is open, and an open appeal stops the purge: past the 72 hours the
        # original is still there, so "the 72 hours are over" would read as already deleted.
        left, urgent = "kept while this appeal is open", False
    return AppealRow(
        id=str(appeal.id),
        appellant=appeal.appellant_display_name,
        appeal_reason=appeal.reason,
        asked_at=appeal.created_at.astimezone(IST).strftime("%a %d %b, %I:%M %p IST"),
        kind="Blocked" if event.action.value == "BLOCK" else "Held",
        why=event.rationale,
        original=message.original_text or "",
        original_language=message.original_language or message.transcript_language or "",
        is_voice=message.original_media_ref is not None or message.transcript is not None,
        transcript=message.transcript or "",
        pivot=message.pivot_text_en or "",
        has_pivot=message.pivot_text_en is not None,
        left=left,
        urgent=urgent,
    )


class AppealsState(rx.State):
    rows: list[AppealRow] = []
    selected_id: str = ""
    note: str = ""
    busy: bool = False
    banner: str = ""
    banner_is_error: bool = False
    source_label: str = ""
    loaded: bool = False

    def _say(self, message: str, *, error: bool) -> None:
        self.banner, self.banner_is_error = message, error

    def load(self) -> None:
        source = get_source()
        self.source_label = source.label
        try:
            items = source.fetch_open()
        except SourceError as exc:
            self._say(str(exc), error=True)
            self.loaded = True
            return
        # Least time left first: those are the ones about to be deleted.
        self.rows = [_to_row(i) for i in sorted(items, key=lambda i: i.quarantine_until)]
        self.loaded = True
        if self.selected_id not in {r.id for r in self.rows}:
            self.selected_id, self.note = "", ""

    def select(self, appeal_id: str) -> None:
        self.selected_id = "" if self.selected_id == appeal_id else appeal_id
        self.note = ""

    def set_note(self, value: str) -> None:
        self.note = value

    @rx.var
    def has_rows(self) -> bool:
        return len(self.rows) > 0

    async def _resolve(self, outcome: str):
        appeal_id = self.selected_id
        row = next((r for r in self.rows if r.id == appeal_id), None)
        if row is None or self.busy:
            return
        self.busy = True
        yield
        try:
            await asyncio.to_thread(
                get_source().resolve, uuid.UUID(appeal_id), outcome, self.note.strip() or None
            )
        except ReviewConflict as exc:
            self.busy = False
            self._say(
                f"Someone else answered this appeal first, or the message changed ({exc}). "
                "The list has been refreshed.",
                error=True,
            )
            self.load()
            return
        except SourceError as exc:
            self.busy = False
            self._say(str(exc), error=True)
            return
        self.busy = False
        self.selected_id, self.note = "", ""
        self._say(
            f"{row.appellant}'s message was sent, and they were told."
            if outcome == "overturned"
            else f"{row.appellant}'s message stays {row.kind.lower()}, and they were told.",
            error=False,
        )
        self.load()

    async def send_it(self):
        async for step in self._resolve("overturned"):
            yield step

    async def keep_it(self):
        async for step in self._resolve("upheld"):
            yield step


def _side(title: str, body, *, muted: bool = False) -> rx.Component:
    return rx.box(
        rx.text(title, style={"font_size": "14px", "color": COLOR["muted"], "font_weight": "700"}),
        rx.text(
            body,
            style={
                "font_size": "17px",
                "line_height": "1.5",
                "color": COLOR["muted"] if muted else COLOR["ink"],
                "overflow_wrap": "anywhere",
                "white_space": "pre-wrap",
            },
        ),
        style={"flex": "1", "min_width": "0"},
    )


def _decision(row: AppealRow) -> rx.Component:
    return rx.box(
        ui.label("A note for the record (the sender never sees it)"),
        ui.text_field(
            "Why you decided this",
            AppealsState.note,
            AppealsState.set_note,
            aria_label="A note for the record",
        ),
        rx.flex(
            ui.big_button(
                "Send the message",
                AppealsState.send_it,
                disabled=AppealsState.busy,
                aria_label=f"Send {row.appellant}'s message",
            ),
            ui.big_button(
                rx.cond(row.kind == "Held", "Keep it held", "Keep it blocked"),
                AppealsState.keep_it,
                primary=False,
                disabled=AppealsState.busy,
                aria_label=f"Keep {row.appellant}'s message as it is",
            ),
            gap="12px",
            wrap="wrap",
            style={"margin_top": "16px"},
        ),
        style={"margin_top": "12px"},
    )


def _card(row: AppealRow) -> rx.Component:
    chosen = AppealsState.selected_id == row.id
    return ui.card(
        rx.flex(
            rx.text(row.appellant, style={"font_weight": "800", "font_size": "20px"}),
            ui.pill(row.kind),
            ui.pill(
                row.left,
                rx.cond(row.urgent, COLOR["error_tint"], COLOR["gold_tint"]),
            ),
            gap="10px",
            align="center",
            wrap="wrap",
        ),
        rx.text(
            f"Asked on {row.asked_at}",
            style={"color": COLOR["muted"], "font_size": "15px", "margin_bottom": "10px"},
        ),
        rx.flex(
            rx.cond(
                row.is_voice,
                _side("Voice note, as heard", rx.cond(row.transcript != "", row.transcript, "—")),
                _side("As sent", row.original),
            ),
            rx.cond(
                row.has_pivot,
                _side("In English (what was checked)", row.pivot),
                _side("In English", "Not made.", muted=True),
            ),
            gap="20px",
            style={"flex_direction": "row", PHONE: {"flex_direction": "column"}},
        ),
        ui.label("Why it was held or blocked"),
        rx.text(row.why, style={"color": COLOR["ink"]}),
        ui.label("The sender says"),
        rx.text(row.appeal_reason, style={"font_style": "italic", "overflow_wrap": "anywhere"}),
        rx.cond(
            chosen,
            _decision(row),
            rx.button(
                "Decide",
                on_click=lambda: AppealsState.select(row.id),
                aria_label=f"Decide {row.appellant}'s appeal",
                style={
                    "margin_top": "14px",
                    "min_height": "48px",
                    "padding": "0 20px",
                    "font_size": "17px",
                    "font_weight": "700",
                    "border_radius": "12px",
                    "cursor": "pointer",
                    "background": COLOR["card"],
                    "color": COLOR["green"],
                    "border": f"2px solid {COLOR['green']}",
                },
            ),
        ),
        custom_attrs={"data-appeal": row.id},
    )


def appeals_page() -> rx.Component:
    return ui.page(
        APPEALS_ROUTE,
        ui.heading(
            "Appeals",
            "A sender asked for a second look. Each one is kept for 72 hours from the hold or "
            "the block; after that the original is deleted. The ones with the least time left come "
            "first.",
        ),
        ui.banner(AppealsState.banner, AppealsState.banner_is_error),
        rx.cond(
            AppealsState.has_rows,
            rx.foreach(AppealsState.rows, _card),
            rx.cond(
                AppealsState.loaded,
                ui.card(
                    rx.text(
                        "No appeals are waiting.", style={"font_size": "18px", "font_weight": "700"}
                    ),
                    rx.text(
                        "When someone asks for a second look at a held or blocked message, "
                        "it appears here.",
                        style={"color": COLOR["muted"]},
                    ),
                ),
                rx.fragment(),
            ),
        ),
        rx.text(
            AppealsState.source_label,
            style={"font_size": "14px", "color": COLOR["muted"], "overflow_wrap": "anywhere"},
        ),
        on_mount=AppealsState.load,
    )

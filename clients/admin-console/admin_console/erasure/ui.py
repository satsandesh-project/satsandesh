"""The Erasure page. Route `/erasure`. Admin only.

A person can ask, from their phone, for what they wrote and said to be deleted and their account
closed (contracts/chat/mydata.py). Each waiting request is a card: who, in which language, when,
their own reason if they gave one, and what erasing them would delete, as counts (the page never
shows what they wrote). Two choices:

  * **Erase their data** is not undoable, so it asks twice: the first press opens a box that says
    exactly what goes and that it cannot be brought back, and only "Yes, erase it all" does it.
  * **Decline** needs a note, written for the person: they read it in their own app.

An admin cannot decide their own request, and someone who is an admin or a moderator cannot be
erased until the role is taken away; the gateway says so and the page shows its words.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from datetime import timedelta, timezone

import reflex as rx

from admin_console.erasure.source import ErasureConflict, get_source
from admin_console.org import ui
from admin_console.org.source import NoClearAnswer
from admin_console.org.ui import COLOR
from admin_console.source import SourceError

ERASURE_ROUTE = "/erasure"
IST = timezone(timedelta(hours=5, minutes=30), "IST")
PHONE = ui.PHONE


def _plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


def impact_words(impact) -> str:
    """ "42 messages, 11 voice notes, 2 questions, ..." for what erasing would delete."""
    if impact is None:
        return "Nothing left to count."
    parts = [
        _plural(impact.messages, "message"),
        _plural(impact.voice_notes, "voice note"),
        _plural(impact.questions, "question"),
        _plural(impact.suggestions, "bhajan suggestion"),
    ]
    return ", ".join(parts) + f". They belong to {_plural(impact.circles, 'circle')}."


@dataclasses.dataclass
class ErasureRow:
    id: str
    name: str
    language: str
    asked_at: str
    reason: str
    has_reason: bool
    impact: str


def _to_row(item) -> ErasureRow:
    request = item.request
    return ErasureRow(
        id=str(request.id),
        name=request.user_display_name,
        language=ui.language_name(request.user_language),
        asked_at=request.requested_at.astimezone(IST).strftime("%a %d %b, %I:%M %p IST"),
        reason=request.reason or "",
        has_reason=bool(request.reason),
        impact=impact_words(item.impact),
    )


class ErasureState(rx.State):
    rows: list[ErasureRow] = []
    selected_id: str = ""
    mode: str = ""  # "", "approve" (the second look) or "decline"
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
            items = source.fetch_pending()
        except SourceError as exc:
            self._say(str(exc), error=True)
            self.loaded = True
            return
        # Oldest first: they have waited longest.
        self.rows = [_to_row(i) for i in sorted(items, key=lambda i: i.request.requested_at)]
        self.loaded = True
        if self.selected_id not in {r.id for r in self.rows}:
            self._close()

    def _close(self) -> None:
        self.selected_id, self.mode, self.note = "", "", ""

    def ask_erase(self, request_id: str) -> None:
        """The first press. Nothing is deleted."""
        self.selected_id, self.mode, self.note = request_id, "approve", ""

    def ask_decline(self, request_id: str) -> None:
        self.selected_id, self.mode, self.note = request_id, "decline", ""

    def cancel(self) -> None:
        self._close()

    def set_note(self, value: str) -> None:
        self.note = value

    @rx.var
    def has_rows(self) -> bool:
        return len(self.rows) > 0

    @rx.var
    def can_decline(self) -> bool:
        return bool(self.note.strip())

    async def _decide(self, decision: str):
        request_id = self.selected_id
        row = next((r for r in self.rows if r.id == request_id), None)
        if row is None or self.busy or self.mode != decision:
            return
        if decision == "decline" and not self.note.strip():
            self._say("Write a note for the person first: they will read it.", error=True)
            return
        self.busy = True
        yield
        try:
            out = await asyncio.to_thread(
                get_source().decide, uuid.UUID(request_id), decision, self.note.strip() or None
            )
        except ErasureConflict as exc:
            self.busy = False
            self._say(
                f"Someone else decided this request first ({exc}). The list has been refreshed.",
                error=True,
            )
            self.load()
            return
        except NoClearAnswer:
            # The gateway erases first and answers after, so this person may already be gone.
            self.busy = False
            self._close()
            self.banner = ""
            self.load()
            stale = " The list could not be refreshed just now." if self.banner else ""
            self._say(
                f"We do not know whether this was done for {row.name}: the gateway gave no clear "
                f"answer. Check the list again in a minute, before trying again: a request that "
                f"was carried out is no longer on it.{stale}",
                error=True,
            )
            return
        except SourceError as exc:
            self.busy = False
            self._say(f"Nothing was changed for {row.name}. {exc}", error=True)
            return
        self.busy = False
        self._close()
        if decision == "approve" and out.report is not None:
            report = out.report
            self._say(
                f"{row.name}'s data was erased and the account closed: "
                f"{_plural(report.messages_erased, 'message')}, "
                f"{_plural(report.media_files_deleted, 'voice file')}, "
                f"{_plural(report.questions_erased, 'question')}.",
                error=False,
            )
        else:
            self._say(
                f"{row.name}'s request was declined, and they can read your note.", error=False
            )
        self.load()

    async def erase(self):
        async for step in self._decide("approve"):
            yield step

    async def decline(self):
        async for step in self._decide("decline"):
            yield step


def _facts(row: ErasureRow) -> rx.Component:
    return rx.box(
        ui.label("Asked in their own words"),
        rx.cond(
            row.has_reason,
            rx.text(row.reason, style={"font_style": "italic", "overflow_wrap": "anywhere"}),
            rx.text("They gave no reason.", style={"color": COLOR["muted"]}),
        ),
        ui.label("What erasing them would delete"),
        rx.text(row.impact),
    )


def _erase_box(row: ErasureRow) -> rx.Component:
    """The second look: what goes, that it is final, and a button that names the person."""
    return rx.box(
        rx.text(
            "This cannot be undone.",
            style={"font_weight": "800", "font_size": "18px", "color": COLOR["saffron"]},
        ),
        rx.text(
            "Everything they wrote or said is deleted for good, including their voice notes, and "
            "their account is closed. Other people's messages to them stay with those people. The "
            "record of what moderators and admins did stays, with their name taken out.",
            style={"margin_top": "6px"},
        ),
        rx.flex(
            ui.big_button(
                "Yes, erase it all",
                ErasureState.erase,
                disabled=ErasureState.busy,
                aria_label="Yes, erase all of " + row.name + "'s data for good",
            ),
            ui.big_button(
                "No, go back",
                ErasureState.cancel,
                primary=False,
                disabled=ErasureState.busy,
                aria_label="No, do not erase " + row.name + "'s data",
            ),
            gap="12px",
            wrap="wrap",
            style={"margin_top": "14px"},
        ),
        style={
            "margin_top": "14px",
            "padding": "14px",
            "border": f"2px solid {COLOR['saffron']}",
            "border_radius": "12px",
            "background": COLOR["error_tint"],
        },
    )


def _decline_box(row: ErasureRow) -> rx.Component:
    return rx.box(
        ui.label("Your note: the person reads this in their own app"),
        ui.text_field(
            "Why this cannot be done now",
            ErasureState.note,
            ErasureState.set_note,
            aria_label="A note for the person",
        ),
        rx.flex(
            ui.big_button(
                "Send the decline",
                ErasureState.decline,
                disabled=ErasureState.busy | ~ErasureState.can_decline,
                aria_label="Decline " + row.name + "'s request and send the note",
            ),
            ui.big_button(
                "Cancel",
                ErasureState.cancel,
                primary=False,
                disabled=ErasureState.busy,
                aria_label="Do not decline " + row.name + "'s request",
            ),
            gap="12px",
            wrap="wrap",
            style={"margin_top": "14px"},
        ),
        style={"margin_top": "12px"},
    )


def _choices(row: ErasureRow) -> rx.Component:
    return rx.flex(
        ui.big_button(
            "Erase their data…",
            lambda: ErasureState.ask_erase(row.id),
            aria_label="Erase " + row.name + "'s data",
        ),
        ui.big_button(
            "Decline…",
            lambda: ErasureState.ask_decline(row.id),
            primary=False,
            aria_label="Decline " + row.name + "'s request",
        ),
        gap="12px",
        wrap="wrap",
        style={"margin_top": "14px"},
    )


def _card(row: ErasureRow) -> rx.Component:
    chosen = ErasureState.selected_id == row.id
    return ui.card(
        rx.flex(
            rx.text(row.name, style={"font_weight": "800", "font_size": "20px"}),
            ui.pill(row.language),
            gap="10px",
            align="center",
            wrap="wrap",
        ),
        rx.text(
            "Asked on " + row.asked_at,
            style={"color": COLOR["muted"], "font_size": "15px"},
        ),
        _facts(row),
        rx.cond(
            chosen & (ErasureState.mode == "approve"),
            _erase_box(row),
            rx.cond(
                chosen & (ErasureState.mode == "decline"),
                _decline_box(row),
                _choices(row),
            ),
        ),
        custom_attrs={"data-erasure": row.id},
    )


def erasure_page() -> rx.Component:
    return ui.page(
        ERASURE_ROUTE,
        ui.heading(
            "Erasure requests",
            "People who asked for what they wrote and said to be deleted. Oldest first. Erasing "
            "cannot be undone, so it asks you twice; declining needs a note the person can read.",
        ),
        ui.banner(ErasureState.banner, ErasureState.banner_is_error),
        rx.cond(
            ErasureState.has_rows,
            rx.foreach(ErasureState.rows, _card),
            rx.cond(
                ErasureState.loaded,
                ui.card(
                    rx.text(
                        "No requests are waiting.",
                        style={"font_size": "18px", "font_weight": "700"},
                    ),
                    rx.text(
                        "When someone asks to be erased from their My data page, it appears here.",
                        style={"color": COLOR["muted"]},
                    ),
                ),
                rx.fragment(),
            ),
        ),
        rx.text(
            ErasureState.source_label,
            style={"font_size": "14px", "color": COLOR["muted"], "overflow_wrap": "anywhere"},
        ),
        on_mount=ErasureState.load,
    )

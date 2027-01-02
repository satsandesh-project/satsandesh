"""
The moderator console (M4, Week 7).

What the proposal asks of this screen (section 7.3): a review queue, the
original and the translation side by side, one-tap release/block, an
appeal thread, and a full audit trail. This scaffold covers the queue, the
side-by-side view, release/block, and the trail. Appeals are Week 9.

What it is NOT, yet: wired to the gateway. The routes it needs
(GET /moderation/queue, POST .../release|block, GET .../events) are M2's
side of issue #65, proposed as contracts/chat/moderation.py in PR #81.
Until they exist this runs on committed fixtures -- see source.py, where
swapping backends is a config change rather than a rewrite.

Three things in here are product requirements, not styling choices, and
should survive any redesign:

1. **Original and pivot are shown together, always.** A moderator reading
   only the English pivot is reviewing a translation of what the sender
   wrote, and devotional idiom is exactly where that goes wrong (the
   "kill my ego" case in the fixtures is the example).
2. **A degraded hold looks different from a judgement.** When the
   classifier failed closed there is no model opinion to read, and
   presenting `confidence 0.0` as if it were a verdict would mislead.
3. **The sender's notice is shown.** "Never silently" (proposal section
   15) is a promise about the sender's experience; a moderator should be
   able to see what the sender was actually told.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid

import reflex as rx

from admin_console.appeals.source import time_left
from admin_console.appeals.ui import APPEALS_ROUTE, appeals_page
from admin_console.audit import AUDIT_ROUTE, audit_page
from admin_console.bhajan.ui import bhajan_suggestions_section
from admin_console.digest import DIGEST_ROUTE, digest_page
from admin_console.exemplars import ROUTE as EXAMPLES_ROUTE
from admin_console.exemplars import TITLE as EXAMPLES_TITLE
from admin_console.exemplars import examples_page
from admin_console.health import HEALTH_ROUTE, health_page
from admin_console.library.page import LIBRARY_ROUTE, library_page
from admin_console.org import register_org_pages
from admin_console.org import ui as org_ui
from admin_console.source import (
    QueueSource,
    ReviewConflict,
    SourceError,
    build_source_from_env,
)
from contracts.chat.moderation import ModerationReviewIn

# The organisation pages' palette for everything neutral, so the queue looks like the rest of
# the console; the four meaning colours below stay the queue's own.
COLOR = {
    "ink": org_ui.COLOR["ink"],
    "muted": org_ui.COLOR["muted"],
    "line": org_ui.COLOR["line"],
    "card": org_ui.COLOR["card"],
    "page": org_ui.COLOR["page"],
    "selected": org_ui.COLOR["green_tint"],
    "hold": "#b45309",
    "block": "#b91c1c",
    "release": "#15803d",
    "degraded": "#7c3aed",
}

# Chosen by the environment (CONSOLE_SOURCE, see source.py), fixture by default.
_source: QueueSource = build_source_from_env()

# How often the open review queue asks for new holds.
REFRESH_MS = 5000


def set_source(source: QueueSource) -> None:
    """Swap the backend. Called by tests, and by whatever wires the real
    gateway in once PR #81's routes exist."""
    global _source
    _source = source


def _fetch_false_hold_rate():
    """The rate tile, or None if it could not be loaded."""
    try:
        return _source.false_hold_rate()
    except SourceError:
        return None


def _fetch_for_refresh(seen: set[str]):
    """Everything an automatic refresh asks the gateway for, so none of it is asked while
    holding the state lock. The rate is asked for only when messages have come or gone."""
    items = _source.fetch_queue().items
    moved = {str(i.message_id) for i in items} != seen
    return items, moved, _fetch_false_hold_rate() if moved else None


@dataclasses.dataclass
class Row:
    """Flattened queue item. Reflex state vars need plain serialisable
    fields, not the contract's nested pydantic models -- and `rx.Base` no
    longer exists in Reflex 0.9.9, so this is a dataclass."""

    message_id: str
    author: str
    target: str
    original_text: str
    original_language: str
    media_uri: str
    pivot_text: str
    has_pivot: bool
    label: str
    action: str
    confidence: str
    rationale: str
    notice_text: str
    degraded: bool
    event_count: int
    latest_event_id: str
    time_left: str
    time_urgent: bool


@dataclasses.dataclass
class TrailRow:
    actor: str
    label: str
    action: str
    rationale: str
    note: str
    created_at: str
    degraded: bool


def _to_row(item) -> Row:
    e = item.latest_event
    # So a moderator can see what is about to be deleted. The server's time, not the latest
    # event's: an upheld appeal records a new event and does not restart the 72 hours.
    if item.quarantine_until is None:
        left, urgent = "time left not known", False
    else:
        left, urgent = time_left(item.quarantine_until)
    return Row(
        message_id=str(item.message_id),
        author=item.author_display_name,
        target=f"{item.target_type}",
        original_text=item.original_text or "",
        original_language=item.original_language or "",
        media_uri=item.original_media_ref.uri if item.original_media_ref else "",
        pivot_text=item.pivot_text_en or "",
        has_pivot=item.pivot_text_en is not None,
        label=e.label.value,
        action=e.action.value,
        confidence="—" if e.confidence is None else f"{e.confidence:.2f}",
        rationale=e.rationale,
        notice_text=e.notice_text or "",
        degraded=e.degraded,
        event_count=item.event_count,
        latest_event_id=str(e.id),
        time_left=left,
        time_urgent=urgent,
    )


class State(rx.State):
    rows: list[Row] = []
    selected_id: str = ""
    trail: list[TrailRow] = []
    note: str = ""
    banner: str = ""
    banner_is_error: bool = False
    source_label: str = ""
    false_hold: str = "—"
    false_hold_detail: str = ""
    stale: str = ""  # the last automatic refresh failed
    changed: str = ""  # the open message is out of date
    # Bumped by every load, so a slower automatic fetch cannot undo a newer one.
    _version: int = 0
    _fetching: bool = False
    _seen: set[str] = set()  # the ids in the last fetch

    def _say(self, message: str, *, error: bool) -> None:
        """Add to the banner rather than replace it. A decision that went
        through and a queue refresh that then failed are both things the
        moderator needs to know; letting the second overwrite the first
        would make a successful release look like it had not happened."""
        self.banner = f"{self.banner} {message}".strip() if self.banner else message
        self.banner_is_error = self.banner_is_error or error

    def load_queue(self) -> None:
        self._version += 1
        self.source_label = _source.label
        try:
            items = _source.fetch_queue().items
        except SourceError as exc:
            # Keep what was on screen: blanking the queue would read as
            # "nothing is waiting", which is the one wrong thing to imply
            # when the truth is "I could not ask".
            self._say(
                f"Could not refresh the queue — {exc} Showing the last list loaded.", error=True
            )
            return
        self.stale = self.changed = ""
        self.rows = [_to_row(i) for i in items]
        self._seen = {r.message_id for r in self.rows}
        self._load_false_hold_rate()
        if self.selected_id and all(r.message_id != self.selected_id for r in self.rows):
            self.selected_id = ""
            self.trail = []

    @rx.event(background=True)
    async def auto_refresh(self, _time: str = ""):
        """Fetches off the state lock, so a slow gateway never delays a moderator's tap."""
        async with self:
            if self._fetching:
                return
            self._fetching = True
            version, seen = self._version, set(self._seen)
        try:
            items, moved, tile, error = None, False, None, ""
            try:
                items, moved, tile = await asyncio.to_thread(_fetch_for_refresh, seen)
            except SourceError as exc:
                error = str(exc)
            async with self:
                self._apply_auto(version, items, error, moved, tile)
        finally:
            async with self:
                self._fetching = False

    def _apply_auto(
        self, version: int, items: list | None, error: str, moved: bool = False, tile=None
    ) -> None:
        """Take in an automatic fetch without changing the message being read."""
        if version != self._version:
            return
        if items is None:
            self.stale = f"Could not refresh the queue — {error} Showing the last list loaded."
            return
        self.stale = ""
        rows = [_to_row(i) for i in items]
        self._seen = {r.message_id for r in rows}
        shown = self._selected_row
        if shown is not None:
            fresh = next((r for r in rows if r.message_id == shown.message_id), None)
            if fresh is None or fresh.latest_event_id != shown.latest_event_id:
                # Keep what is on screen: a decision made on it is refused by the source,
                # rather than applied to something this moderator has not read.
                at = self.rows.index(shown)
                rows = [r for r in rows if r.message_id != shown.message_id]
                rows.insert(at, shown)
                self.changed = (
                    "This message changed while you had it open. "
                    "Go back to the queue to see where it stands."
                )
            else:
                self.changed = ""
        self.rows = rows
        if moved:
            self._show_false_hold_rate(tile)

    def _load_false_hold_rate(self) -> None:
        self._show_false_hold_rate(_fetch_false_hold_rate())

    def _show_false_hold_rate(self, tile) -> None:
        if tile is None:
            self.false_hold, self.false_hold_detail = "—", "Could not load this figure."
            return
        if tile.rate is None:
            self.false_hold = "—"
            self.false_hold_detail = f"No holds reviewed in the last {tile.window_days} days."
            return
        self.false_hold = f"{round(100 * tile.rate)}%"
        self.false_hold_detail = (
            f"{tile.released} of {tile.reviewed} reviewed holds were released, "
            f"last {tile.window_days} days."
        )

    def not_a_problem(self) -> None:
        """Teach the filter this phrase, then release the message."""
        row = self._selected_row
        if row is None:
            return
        try:
            _source.add_exemplar(uuid.UUID(row.message_id))
        except (ReviewConflict, SourceError) as exc:
            self.banner = ""
            self.banner_is_error = False
            self._say(f"Not applied — {exc}", error=True)
            return
        self._review(release=True)
        self._say("Saved as an example the filter will not hold again.", error=False)

    def select(self, message_id: str) -> None:
        if self.changed:
            self.load_queue()
        self.selected_id = message_id
        self.note = ""
        self.banner = ""
        self.banner_is_error = False
        try:
            out = _source.fetch_events(uuid.UUID(message_id))
        except SourceError as exc:
            self.trail = []
            self._say(f"Could not load the audit trail — {exc}", error=True)
            return
        self.trail = [
            TrailRow(
                actor=e.actor_kind.value,
                label=e.label.value,
                action=e.action.value,
                rationale=e.rationale,
                note=e.note or "",
                created_at=e.created_at.strftime("%Y-%m-%d %H:%M"),
                degraded=e.degraded,
            )
            for e in out.events
        ]

    def back_to_queue(self) -> None:
        """On a phone the queue and the review take turns on the screen; this
        is the way back. The banner stays: it may be reporting a decision."""
        self.selected_id = ""
        self.trail = []
        self.note = ""
        if self.changed:
            self.load_queue()

    def set_note(self, value: str) -> None:
        self.note = value

    @property
    def _selected_row(self) -> Row | None:
        return next((r for r in self.rows if r.message_id == self.selected_id), None)

    def _review(self, release: bool) -> None:
        row = self._selected_row
        if row is None:
            return
        body = ModerationReviewIn(
            note=self.note or None,
            # Optimistic concurrency: if someone else decided this message
            # while it sat open here, the source raises rather than
            # overwriting a decision this moderator never saw.
            expected_event_id=uuid.UUID(row.latest_event_id),
        )
        try:
            out = _source.review(uuid.UUID(self.selected_id), release=release, body=body)
        except ReviewConflict as exc:
            self.banner = ""
            self.banner_is_error = False
            self._say(f"Not applied — {exc}", error=True)
            self.load_queue()
            return
        except SourceError as exc:
            # Not applied, and not a conflict: the decision did not happen.
            # Keep the selection so the moderator can simply try again.
            self.banner = ""
            self.banner_is_error = False
            self._say(f"Not applied — {exc}", error=True)
            return
        verb = "Released" if release else "Blocked"
        self.banner = ""
        self.banner_is_error = False
        self._say(
            f"{verb}. Sender notified."
            if out.notice_sent
            else f"{verb}, but the sender has NOT been notified yet.",
            error=not out.notice_sent,
        )
        self.selected_id = ""
        self.trail = []
        self.load_queue()

    def release(self) -> None:
        self._review(release=True)

    def block(self) -> None:
        self._review(release=False)


# Below 768px (the `sm` breakpoint of both Reflex and Radix) is a phone: one column,
# and the queue and the review take turns on the screen instead of sharing it. Which
# one shows depends on state, and a breakpoint value cannot, so each pane carries
# `data-open` and these rules read it.
PHONE = "@media (max-width: 767px)"
WIDE = "@media (min-width: 768px)"
OPEN = rx.cond(State.selected_id != "", "true", "false")
# A decision is one tap on a phone: Radix's default button is 32px tall, under the 44px a
# finger needs; Release and Block sit next to each other, where a miss is the worst mistake.
TOUCH = {"min_height": "48px", "padding": "0 22px", "font_weight": "700"}


def _pill(text: rx.Var | str, color: str) -> rx.Component:
    return rx.text(
        text,
        style={
            "font_size": "0.75rem",
            "font_weight": "700",
            "color": color,
            "border": f"1px solid {color}",
            "border_radius": "999px",
            "padding": "1px 8px",
        },
    )


def queue_row(row: Row) -> rx.Component:
    return rx.box(
        rx.hstack(
            _pill(row.label, COLOR["hold"]),
            rx.cond(row.degraded, _pill("no model verdict", COLOR["degraded"]), rx.fragment()),
            _pill(row.time_left, rx.cond(row.time_urgent, COLOR["degraded"], COLOR["muted"])),
            rx.spacer(),
            rx.cond(
                row.event_count > 1,
                rx.text(
                    f"{row.event_count} events",
                    style={"font_size": "0.75rem", "color": COLOR["muted"]},
                ),
                rx.fragment(),
            ),
            width="100%",
        ),
        rx.text(row.author, style={"font_weight": "700", "color": COLOR["ink"]}),
        rx.text(
            rx.cond(row.has_pivot, row.pivot_text, row.original_text),
            no_of_lines=2,
            style={"font_size": "0.9rem", "color": COLOR["muted"]},
        ),
        on_click=lambda: State.select(row.message_id),
        style={
            "padding": "12px 14px",
            "border_bottom": f"1px solid {COLOR['line']}",
            "cursor": "pointer",
            "background": rx.cond(
                State.selected_id == row.message_id, COLOR["selected"], "transparent"
            ),
        },
    )


def side_by_side(row: Row) -> rx.Component:
    """Requirement, not layout preference -- see this module's docstring. On a
    phone the two are stacked, original first: still both on screen together."""
    return rx.flex(
        rx.vstack(
            rx.text(
                f"Original ({row.original_language})",
                style={"font_size": "0.75rem", "color": COLOR["muted"], "font_weight": "700"},
            ),
            rx.cond(
                row.original_text != "",
                rx.text(row.original_text, style={"color": COLOR["ink"]}),
                rx.text(
                    f"Voice note — {row.media_uri}",
                    style={"color": COLOR["muted"], "font_style": "italic"},
                ),
            ),
            align_items="flex-start",
            style={"width": "100%", WIDE: {"width": "50%"}},
        ),
        rx.vstack(
            rx.text(
                "English pivot (what the classifier read)",
                style={"font_size": "0.75rem", "color": COLOR["muted"], "font_weight": "700"},
            ),
            rx.cond(
                row.has_pivot,
                rx.text(row.pivot_text, style={"color": COLOR["ink"]}),
                rx.text(
                    "No pivot — the pipeline failed before producing one. "
                    "You are reviewing the original alone.",
                    style={"color": COLOR["degraded"], "font_style": "italic"},
                ),
            ),
            align_items="flex-start",
            style={"width": "100%", WIDE: {"width": "50%"}},
        ),
        direction={"initial": "column", "sm": "row"},
        align_items="flex-start",
        gap="16px",
        width="100%",
    )


def detail(row: Row) -> rx.Component:
    return rx.vstack(
        rx.box(
            rx.button(
                "← Back to the queue",
                on_click=State.back_to_queue,
                variant="soft",
                size="3",
                style=TOUCH,
            ),
            style={WIDE: {"display": "none"}},
        ),
        rx.heading(row.author, size="5"),
        side_by_side(row),
        rx.divider(),
        rx.cond(
            row.degraded,
            rx.callout(
                "The classifier failed closed on this message — there is no model "
                "verdict to weigh. Decide on the text alone.",
                color_scheme="purple",
            ),
            rx.text(
                f"Classifier: {row.label} · {row.action} · confidence {row.confidence}",
                style={"font_size": "0.85rem", "color": COLOR["muted"]},
            ),
        ),
        rx.text(row.rationale, style={"font_size": "0.9rem", "color": COLOR["ink"]}),
        rx.cond(
            row.notice_text != "",
            rx.box(
                rx.text(
                    "The sender was told:",
                    style={"font_size": "0.75rem", "color": COLOR["muted"], "font_weight": "700"},
                ),
                rx.text(row.notice_text, style={"font_size": "0.9rem"}),
                style={
                    "background": COLOR["page"],
                    "padding": "8px 10px",
                    "border_radius": "8px",
                    "width": "100%",
                },
            ),
            rx.fragment(),
        ),
        rx.divider(),
        rx.text_area(
            value=State.note,
            on_change=State.set_note,
            placeholder="Note for the record (what the appeal will be answered against)",
            style={"width": "100%", "min_height": "70px"},
        ),
        rx.hstack(
            rx.button(
                "Release", on_click=State.release, color_scheme="green", size="3", style=TOUCH
            ),
            rx.button("Block", on_click=State.block, color_scheme="red", size="3", style=TOUCH),
            spacing="4",
        ),
        rx.cond(
            # Never for a failure hold, a harmful verdict, or a message with no English text.
            ~row.degraded & (row.label != "E_HARMFUL") & row.has_pivot,
            rx.button(
                "Not a problem: add as exemplar",
                on_click=State.not_a_problem,
                variant="outline",
                color_scheme="green",
                size="3",
                style={**TOUCH, "height": "auto", "white_space": "normal"},
            ),
            rx.fragment(),
        ),
        rx.divider(),
        rx.text("Audit trail", style={"font_weight": "700", "color": COLOR["ink"]}),
        rx.foreach(
            State.trail,
            lambda t: rx.box(
                rx.hstack(
                    _pill(t.actor, COLOR["muted"]),
                    rx.text(f"{t.label} · {t.action}", style={"font_size": "0.85rem"}),
                    rx.spacer(),
                    rx.text(t.created_at, style={"font_size": "0.75rem", "color": COLOR["muted"]}),
                    width="100%",
                ),
                rx.text(t.rationale, style={"font_size": "0.85rem", "color": COLOR["muted"]}),
                rx.cond(
                    t.note != "",
                    rx.text(f"Note: {t.note}", style={"font_size": "0.85rem"}),
                    rx.fragment(),
                ),
                style={"padding": "8px 0", "border_bottom": f"1px solid {COLOR['line']}"},
            ),
        ),
        align_items="flex-start",
        spacing="3",
        # On a wide screen the text ran 1,500px across; this keeps the review readable.
        style={"padding": "18px 20px", "width": "100%", "max_width": "880px"},
    )


def _empty_queue() -> rx.Component:
    return rx.box(
        rx.text("Nothing is waiting for review.", style={"font_weight": "700"}),
        rx.text(
            "Messages the classifier holds appear here. New ones show up by themselves.",
            style={"color": COLOR["muted"], "margin_top": "4px"},
        ),
        style={"padding": "20px"},
    )


def false_hold_tile() -> rx.Component:
    return rx.box(
        rx.text("False-hold rate", style={"font_size": "0.85rem", "color": COLOR["muted"]}),
        rx.text(State.false_hold, style={"font_size": "1.6rem", "font_weight": "700"}),
        rx.text(State.false_hold_detail, style={"font_size": "0.85rem", "color": COLOR["muted"]}),
        style={
            "margin": "12px 16px 0",
            "padding": "10px 14px",
            "max_width": "420px",
            "border": f"1px solid {COLOR['line']}",
            "border_radius": "10px",
            "background": COLOR["card"],
        },
    )


def index() -> rx.Component:
    return org_ui.full_frame(
        "/",
        # The same banner as the other pages: a live region a screen reader announces.
        rx.box(
            org_ui.banner(State.banner, State.banner_is_error),
            org_ui.banner(State.stale, True),
            org_ui.banner(State.changed, True),
            style={"padding": "0 16px", "& > [role=status] > div": {"margin": "12px 0"}},
        ),
        false_hold_tile(),
        # Draws nothing: its tick is what refreshes the queue while this page is open.
        rx.moment(
            interval=REFRESH_MS,
            format="HH:mm:ss",
            on_change=State.auto_refresh,
            display="none",
        ),
        rx.flex(
            rx.box(
                rx.cond(
                    State.rows.length() > 0,
                    rx.foreach(State.rows, queue_row),
                    _empty_queue(),
                ),
                # Which data the queue is showing, as on the other pages.
                rx.text(
                    State.source_label,
                    style={
                        "font_size": "14px",
                        "color": COLOR["muted"],
                        "padding": "12px 14px",
                        "overflow_wrap": "anywhere",
                    },
                ),
                custom_attrs={"data-open": OPEN},
                style={
                    "width": "100%",
                    "height": "100%",
                    "overflow_y": "auto",
                    "background": COLOR["card"],
                    PHONE: {
                        "height": "auto",
                        "overflow_y": "visible",
                        "&[data-open='true']": {"display": "none"},
                    },
                    WIDE: {"width": "380px", "border_right": f"1px solid {COLOR['line']}"},
                },
            ),
            rx.box(
                rx.cond(
                    State.selected_id != "",
                    rx.foreach(
                        State.rows.to(list[Row]),
                        lambda r: rx.cond(
                            r.message_id == State.selected_id, detail(r), rx.fragment()
                        ),
                    ),
                    rx.cond(
                        State.rows.length() > 0,
                        rx.text(
                            "Select a message to review.",
                            style={"padding": "20px", "color": COLOR["muted"]},
                        ),
                        rx.fragment(),
                    ),
                ),
                custom_attrs={"data-open": OPEN},
                # "Select a message" is only worth the space beside the list.
                style={
                    "flex": "1",
                    "height": "100%",
                    "overflow_y": "auto",
                    "background": COLOR["card"],
                    PHONE: {"&[data-open='false']": {"display": "none"}},
                },
            ),
            # Bhajan suggestions: a column of their own; on a phone, under the queue.
            rx.box(
                bhajan_suggestions_section(),
                custom_attrs={"data-open": OPEN},
                style={
                    "width": "100%",
                    "flex_shrink": "0",
                    "overflow_y": "auto",
                    "background": COLOR["card"],
                    PHONE: {
                        "border_top": f"1px solid {COLOR['line']}",
                        "overflow_y": "visible",
                        "&[data-open='true']": {"display": "none"},
                    },
                    WIDE: {
                        "width": "320px",
                        "height": "100%",
                        "border_left": f"1px solid {COLOR['line']}",
                    },
                },
            ),
            align_items="stretch",
            width="100%",
            style={
                "flex": "1",
                "min_height": "0",
                PHONE: {"flex_direction": "column", "overflow_y": "auto"},
            },
        ),
        on_mount=State.load_queue,
    )


app = rx.App(theme=rx.theme(appearance="light"))
app.add_page(index, title="SatSandesh — Review queue")
app.add_page(appeals_page, route=APPEALS_ROUTE, title="SatSandesh — Appeals")
app.add_page(health_page, route=HEALTH_ROUTE, title="SatSandesh — Health")
register_org_pages(app)
app.add_page(examples_page, route=EXAMPLES_ROUTE, title=EXAMPLES_TITLE)
app.add_page(digest_page, route=DIGEST_ROUTE, title="SatSandesh — Print the week")
app.add_page(audit_page, route=AUDIT_ROUTE, title="SatSandesh — Audit log")
app.add_page(library_page, route=LIBRARY_ROUTE, title="SatSandesh — Library")

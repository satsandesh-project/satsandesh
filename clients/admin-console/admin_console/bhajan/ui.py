"""The "Bhajan suggestions" section of the review queue page.

Each pending suggestion shows its name, who suggested it and when, and the note with any pasted
link clickable. **Decline** settles it. **Add to a bhajan session** opens a small form: choose an
upcoming session, check the song's name (filled in from the suggestion), choose the lyrics file and
the recording from this device, then **Add** (see `source.py` for the four steps).
"""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import timedelta, timezone

import reflex as rx

from admin_console.bhajan.source import (
    BhajanFileError,
    SongSavedError,
    get_source,
    note_parts,
    prepare_song,
)
from admin_console.source import SourceError
from contracts.chat.karaoke import MAX_TITLE_LENGTH

UPLOAD_ID = "bhajan_files"
IST = timezone(timedelta(hours=5, minutes=30), "IST")

COLOR = {
    "ink": "#1f2933",
    "muted": "#6b7280",
    "line": "#e5e7eb",
    "page": "#f7f7f5",
    "accent": "#b45309",
}


@dataclasses.dataclass
class NotePart:
    text: str
    is_link: bool


@dataclasses.dataclass
class SuggestionRow:
    id: str
    title: str
    by: str
    when: str
    note: list[NotePart]
    has_note: bool


def _when(moment) -> str:
    return moment.astimezone(IST).strftime("%a %d %b, %I:%M %p IST")


def _to_row(s) -> SuggestionRow:
    return SuggestionRow(
        id=s.id,
        title=s.title,
        by=s.suggested_by_name,
        when=_when(s.created_at),
        note=[NotePart(t, link) for t, link in note_parts(s.note or "")],
        has_note=bool((s.note or "").strip()),
    )


class BhajanState(rx.State):
    suggestions: list[SuggestionRow] = []
    session_labels: list[str] = []
    session_ids: list[str] = []
    open_id: str = ""
    song_title: str = ""
    session_label: str = ""
    busy: bool = False
    message: str = ""
    message_is_error: bool = False

    def _say(self, message: str, *, error: bool) -> None:
        self.message = message
        self.message_is_error = error

    def load(self) -> None:
        source = get_source()
        try:
            pending = source.pending_suggestions()
            sessions = source.upcoming_sessions()
        except SourceError as exc:
            self._say(str(exc), error=True)
            return
        self.suggestions = [_to_row(s) for s in pending]
        self.session_ids = [s.id for s in sessions]
        self.session_labels = [f"{s.title} — {_when(s.start_at)}" for s in sessions]
        if self.open_id and self.open_id not in {s.id for s in self.suggestions}:
            self.open_id = ""

    def open_add(self, suggestion_id: str) -> None:
        row = next((s for s in self.suggestions if s.id == suggestion_id), None)
        if row is None:
            return
        self.open_id = suggestion_id
        self.song_title = row.title
        self.session_label = self.session_labels[0] if self.session_labels else ""
        self.message = ""

    def close_add(self) -> None:
        self.open_id = ""

    def set_song_title(self, value: str) -> None:
        self.song_title = value

    def set_session_label(self, value: str) -> None:
        self.session_label = value

    def decline(self, suggestion_id: str) -> None:
        row = next((s for s in self.suggestions if s.id == suggestion_id), None)
        try:
            get_source().decline(suggestion_id)
        except SourceError as exc:
            self._say(str(exc), error=True)
            return
        self._say(f"Declined “{row.title if row else 'the suggestion'}”.", error=False)
        if self.open_id == suggestion_id:
            self.open_id = ""
        self.load()

    async def add_selected(self, files: list[rx.UploadFile]):
        """The upload handler behind **Add**: read the chosen files, check them, then the four
        gateway calls. Nothing is sent if the files or the choices are wrong."""
        if not self.open_id:
            return
        if self.session_label not in self.session_labels:
            self._say("Choose the bhajan session to add it to.", error=True)
            return
        title = self.song_title.strip()
        if not title:
            self._say("The song needs a name.", error=True)
            return
        chosen = []
        for f in files:
            name = getattr(f, "name", None) or getattr(f, "filename", None) or ""
            chosen.append((name, await f.read()))
        try:
            prepared = prepare_song(title, chosen)
        except BhajanFileError as exc:
            self._say(str(exc), error=True)
            return
        session_id = self.session_ids[self.session_labels.index(self.session_label)]
        session_label = self.session_label
        suggestion_id = self.open_id
        self.busy = True
        yield
        try:
            await asyncio.to_thread(
                get_source().add_to_session, suggestion_id, session_id, prepared
            )
        except SongSavedError as exc:
            # Step 1 worked, so pressing Add again would save the song a second time: close the
            # panel and clear the files, and say where to finish by hand.
            self.busy = False
            self.open_id = ""
            self._say(
                f"{exc} Do not press Add again: the song is already saved. "
                "Finish it on /sing-admin.",
                error=True,
            )
            self.load()
            yield rx.clear_selected_files(UPLOAD_ID)
            return
        except SourceError as exc:
            self.busy = False
            self._say(str(exc), error=True)
            return
        self.busy = False
        self.open_id = ""
        self._say(f"Added “{title}” to {session_label}.", error=False)
        self.load()
        yield rx.clear_selected_files(UPLOAD_ID)


def _note(row: SuggestionRow) -> rx.Component:
    return rx.text(
        rx.foreach(
            row.note,
            lambda part: rx.cond(
                part.is_link,
                rx.link(part.text, href=part.text, is_external=True),
                rx.text.span(part.text),
            ),
        ),
        style={"font_size": "0.9rem", "color": COLOR["ink"], "overflow_wrap": "anywhere"},
    )


def _add_form() -> rx.Component:
    return rx.vstack(
        rx.text("Bhajan session", style={"font_weight": "700", "font_size": "0.85rem"}),
        rx.cond(
            BhajanState.session_labels.length() > 0,
            rx.select(
                BhajanState.session_labels,
                value=BhajanState.session_label,
                on_change=BhajanState.set_session_label,
                width="100%",
            ),
            rx.text(
                "No upcoming bhajan session. Schedule one on /sing-admin first.",
                style={"color": COLOR["accent"], "font_size": "0.9rem"},
            ),
        ),
        rx.text("Song name", style={"font_weight": "700", "font_size": "0.85rem"}),
        rx.input(
            value=BhajanState.song_title,
            on_change=BhajanState.set_song_title,
            max_length=MAX_TITLE_LENGTH,
            width="100%",
        ),
        rx.text(
            "Lyrics file and recording",
            style={"font_weight": "700", "font_size": "0.85rem"},
        ),
        rx.upload(
            rx.vstack(
                rx.button("Choose the two files", type="button", variant="soft"),
                rx.text(
                    "The lyrics (.json) and the recording (mp3, m4a, ogg or webm), "
                    "from this device. Or drop them here.",
                    style={"font_size": "0.8rem", "color": COLOR["muted"]},
                ),
                align_items="center",
            ),
            id=UPLOAD_ID,
            multiple=True,
            max_files=2,
            accept={
                "application/json": [".json"],
                "audio/*": [".mp3", ".m4a", ".mp4", ".aac", ".ogg", ".oga", ".opus", ".webm"],
            },
            style={
                "border": f"1px dashed {COLOR['muted']}",
                "border_radius": "8px",
                "padding": "14px",
                "width": "100%",
            },
        ),
        rx.foreach(
            rx.selected_files(UPLOAD_ID),
            lambda name: rx.text(name, style={"font_size": "0.85rem"}),
        ),
        rx.hstack(
            rx.button(
                rx.cond(BhajanState.busy, "Adding…", "Add"),
                on_click=BhajanState.add_selected(rx.upload_files(upload_id=UPLOAD_ID)),
                disabled=BhajanState.busy | (BhajanState.session_labels.length() == 0),
                color_scheme="green",
            ),
            rx.button(
                "Cancel",
                on_click=[BhajanState.close_add, rx.clear_selected_files(UPLOAD_ID)],
                variant="outline",
                disabled=BhajanState.busy,
            ),
        ),
        align_items="flex-start",
        width="100%",
        style={"padding": "10px 0 4px"},
    )


def _suggestion(row: SuggestionRow) -> rx.Component:
    return rx.vstack(
        rx.text(row.title, style={"font_weight": "700"}),
        rx.text(
            "Suggested by ",
            row.by,
            ", ",
            row.when,
            style={"font_size": "0.8rem", "color": COLOR["muted"]},
        ),
        rx.cond(row.has_note, _note(row), rx.fragment()),
        rx.cond(
            BhajanState.open_id == row.id,
            _add_form(),
            rx.hstack(
                rx.button(
                    "Add to a bhajan session",
                    on_click=BhajanState.open_add(row.id),
                    color_scheme="green",
                    size="1",
                ),
                rx.button(
                    "Decline",
                    on_click=BhajanState.decline(row.id),
                    color_scheme="red",
                    variant="outline",
                    size="1",
                ),
            ),
        ),
        align_items="flex-start",
        spacing="1",
        width="100%",
        style={"padding": "10px 0", "border_bottom": f"1px solid {COLOR['line']}"},
    )


def bhajan_suggestions_section() -> rx.Component:
    """The queue screen's third column. Its contents only: the page sets its width."""
    return rx.box(
        rx.el.h2(
            "Bhajan suggestions (",
            BhajanState.suggestions.length(),
            ")",
            style={"font_weight": "700", "font_size": "1.05rem", "padding": "12px 0 8px"},
        ),
        rx.cond(
            BhajanState.message != "",
            rx.callout(
                BhajanState.message,
                color_scheme=rx.cond(BhajanState.message_is_error, "red", "green"),
                size="1",
            ),
            rx.fragment(),
        ),
        rx.cond(
            BhajanState.suggestions.length() > 0,
            rx.foreach(BhajanState.suggestions, _suggestion),
            rx.text(
                "No bhajan suggestions waiting.",
                style={"color": COLOR["muted"], "padding": "6px 0"},
            ),
        ),
        on_mount=BhajanState.load,
        width="100%",
        style={"padding": "0 14px 14px"},
    )

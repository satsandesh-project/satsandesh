"""The library page's parts: the item cards and the "Add item" form."""

from __future__ import annotations

import reflex as rx

from admin_console.library.state import UPLOAD_ID, ItemRow, LibraryState
from admin_console.org import ui
from admin_console.org.ui import COLOR

MUTED = {"color": COLOR["muted"]}


def _preview(row: ItemRow) -> rx.Component:
    source = LibraryState.previews[row.id]
    return rx.match(
        LibraryState.preview_kinds[row.id],
        ("image", rx.image(src=source, alt=row.heading, max_width="100%", max_height="220px")),
        ("audio", rx.el.audio(src=source, controls=True, style={"width": "100%"})),
        ("note", rx.text(source)),
        rx.text("No preview.", style=MUTED),
    )


def _titles(row: ItemRow) -> rx.Component:
    typed = {"te": row.title_te, "hi": row.title_hi, "en": row.title_en}
    return rx.box(
        *[
            rx.text(name + ": ", rx.cond(typed[code] != "", typed[code], "—"))
            for code, name in ui.LANGUAGES
        ]
    )


def _title_fields(values: dict, setters: dict, purpose: str) -> list[rx.Component]:
    return [
        ui.text_field(
            f"Title in {name}", values[code], setters[code], aria_label=f"{purpose} in {name}"
        )
        for code, name in ui.LANGUAGES
    ]


def _editor(row: ItemRow) -> rx.Component:
    values = {"te": LibraryState.edit_te, "hi": LibraryState.edit_hi, "en": LibraryState.edit_en}
    setters = {
        "te": LibraryState.set_edit_te,
        "hi": LibraryState.set_edit_hi,
        "en": LibraryState.set_edit_en,
    }
    return rx.cond(
        LibraryState.edit_id == row.id,
        rx.vstack(
            *_title_fields(values, setters, "New title"),
            rx.flex(
                ui.big_button("Save titles", LibraryState.save_titles),
                ui.big_button("Cancel", LibraryState.cancel_edit, primary=False),
                gap="12px",
                wrap="wrap",
            ),
            width="100%",
        ),
        ui.big_button("Edit titles", LibraryState.start_edit(row.id), primary=False),
    )


def item_card(row: ItemRow) -> rx.Component:
    return ui.card(
        rx.flex(
            ui.pill(row.kind),
            ui.pill(row.category),
            ui.pill(rx.cond(row.approved, "Approved: yes", "Approved: no")),
            gap="8px",
            wrap="wrap",
        ),
        _titles(row),
        _preview(row),
        rx.flex(
            rx.cond(
                row.approved,
                ui.big_button("Withdraw", LibraryState.withdraw(row.id), primary=False),
                ui.big_button("Approve", LibraryState.approve(row.id)),
            ),
            _editor(row),
            gap="12px",
            wrap="wrap",
            align="start",
            style={"margin_top": "12px"},
        ),
    )


def item_list(approved: bool, heading: str) -> rx.Component:
    """The items waiting for approval, or the approved ones."""
    return rx.box(
        rx.heading(heading, size="5", style={"margin_bottom": "8px"}),
        rx.foreach(
            LibraryState.items,
            lambda row: rx.cond(row.approved == approved, item_card(row), rx.fragment()),
        ),
    )


def _song_picker() -> rx.Component:
    return rx.box(
        ui.label("Bhajan"),
        rx.select.root(
            rx.select.trigger(
                placeholder="Choose a bhajan", aria_label="Bhajan", style=ui.SELECT_TRIGGER_STYLE
            ),
            rx.select.content(
                rx.foreach(
                    LibraryState.songs, lambda song: rx.select.item(song.title, value=song.id)
                )
            ),
            value=LibraryState.song_id,
            on_change=LibraryState.set_song_id,
            size="3",
        ),
        rx.box(
            ui.big_button("Add", LibraryState.add_bhajan, disabled=LibraryState.busy),
            margin_top="20px",
        ),
    )


def _file_picker() -> rx.Component:
    return rx.box(
        ui.label("File"),
        rx.upload(
            rx.text("Choose a file, or drop it here. Pictures or recordings, up to 5 MB."),
            id=UPLOAD_ID,
            max_files=1,
            accept={
                "image/*": [".jpg", ".jpeg", ".png", ".webp"],
                "audio/*": [".mp3", ".ogg", ".oga", ".opus", ".m4a", ".mp4", ".webm"],
            },
            style={"border": f"1px dashed {COLOR['field_border']}", "padding": "20px"},
        ),
        rx.foreach(rx.selected_files(UPLOAD_ID), rx.text),
        rx.box(
            ui.big_button(
                "Add",
                LibraryState.add(rx.upload_files(upload_id=UPLOAD_ID)),
                disabled=LibraryState.busy,
            ),
            margin_top="20px",
        ),
    )


def add_form() -> rx.Component:
    values = {"te": LibraryState.title_te, "hi": LibraryState.title_hi, "en": LibraryState.title_en}
    setters = {
        "te": LibraryState.set_title_te,
        "hi": LibraryState.set_title_hi,
        "en": LibraryState.set_title_en,
    }
    return ui.card(
        rx.heading("Add item", size="5"),
        ui.label("Kind"),
        ui.select(
            ["image", "greeting", "bhajan"],
            LibraryState.kind,
            LibraryState.set_kind,
            "Kind of item",
        ),
        ui.label("Titles"),
        rx.vstack(*_title_fields(values, setters, "Title"), width="100%"),
        ui.label("Category"),
        ui.text_field("Example: Festivals", LibraryState.category, LibraryState.set_category),
        rx.cond(LibraryState.kind == "bhajan", _song_picker(), _file_picker()),
    )

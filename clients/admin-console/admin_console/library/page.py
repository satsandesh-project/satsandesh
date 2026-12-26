"""The Library page: add pictures, greetings and bhajans, and approve them. Route `/library`."""

from __future__ import annotations

import reflex as rx

from admin_console.library import ui as parts
from admin_console.library.state import LibraryState
from admin_console.org import ui
from admin_console.org.ui import COLOR

LIBRARY_ROUTE = "/library"


def library_page() -> rx.Component:
    return ui.page(
        LIBRARY_ROUTE,
        ui.heading("Library", "Pictures, greetings and bhajans that people can share."),
        ui.banner(LibraryState.error, LibraryState.error != ""),
        ui.columns(
            rx.box(
                parts.item_list(False, "Waiting for approval"),
                parts.item_list(True, "Approved"),
            ),
            parts.add_form(),
        ),
        rx.text(LibraryState.source_label, style={"color": COLOR["muted"], "font_size": "14px"}),
        on_mount=LibraryState.load,
        two_up=True,
    )

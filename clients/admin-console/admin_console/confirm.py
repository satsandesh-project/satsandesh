"""The confirm step for a dangerous action: say in plain words who and what is affected,
ask for one typed word, and only then act.

The page keeps its own state: what is pending, the typed text and the hint. Its handler
must check `matches` itself; a button on screen is not a safeguard. The button is never
greyed out, because a dead button does not say why: pressing it early shows the hint.

The word is a fixed English one rather than the person's name, which may be in a script
the admin cannot type.
"""

from __future__ import annotations

import reflex as rx

from admin_console.org import ui


def matches(typed: str, word: str) -> bool:
    return typed.strip().casefold() == word.casefold()


def hint(word: str) -> str:
    return f"Nothing has changed. To go ahead, type the word {word} in the box first."


def panel(
    *,
    lines,
    word: str,
    value,
    on_type,
    problem,
    confirm_label: str,
    on_confirm,
    on_cancel,
    subject="",
) -> rx.Component:
    """`lines` is the preview, one sentence each (a list, or a list state var). `subject` is
    who or what is affected, added to the buttons' names for a screen reader."""
    cancel_label = "No, keep them"
    label = f"Type {word} to confirm"
    return rx.box(
        rx.text("Please check first", style={"font_weight": "700"}),
        rx.foreach(lines, lambda line: rx.text(line, style={"margin_top": "6px"})),
        ui.label(label),
        # No placeholder: grey text reading "remove" looks as if it is already typed.
        ui.text_field("", value, on_type, aria_label=label, auto_focus=True),
        rx.box(
            rx.cond(problem != "", rx.text(problem, style={"margin_top": "8px"}), rx.fragment()),
            role="alert",  # spoken at once; the page's own live region is for results
        ),
        rx.flex(
            ui.big_button(confirm_label, on_confirm, aria_label=confirm_label + ": " + subject),
            ui.big_button(
                cancel_label, on_cancel, primary=False, aria_label=cancel_label + ": " + subject
            ),
            gap="12px",
            wrap="wrap",
            style={"margin_top": "12px"},
        ),
        style={
            "width": "100%",
            "padding": "16px",
            "border": f"2px solid {ui.COLOR['saffron']}",
            "border_radius": "12px",
            "overflow_wrap": "anywhere",
        },
    )

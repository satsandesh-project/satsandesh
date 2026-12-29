"""The Contacts page (`/contacts`): who is told when something is wrong, and which
devices have alerts. The console writes the list; the monitor reads it.
"""

from __future__ import annotations

import dataclasses
import sqlite3
import time

import reflex as rx
from alerting import contacts

from admin_console import alerts, alerts_device, incidents
from admin_console.org import ui
from admin_console.org.ui import COLOR

CONTACTS_ROUTE = "/contacts"
# The times are the monitor's defaults (alerting/lifecycle.py, Timing).
LEVELS = [
    "From the start",
    "If something serious is unanswered for 15 minutes",
    "If something serious is unanswered for 45 minutes",
]
NO_MONITOR = "The monitor's folder is not set, so there is no list to keep."


@dataclasses.dataclass
class Row:
    number: int
    name: str
    email: str
    phone: str
    level: str
    quiet: str


@dataclasses.dataclass
class Device:
    number: str  # a hash of the address, which is never sent to the page
    who: str
    added: str


def _book() -> contacts.Contacts:
    return contacts.Contacts(alerts.folder() / "contacts.db")


def _rows() -> list[Row]:
    return [
        Row(
            number=p["id"],
            name=p["name"],
            email=p["email"],
            phone=p["phone"],
            level=LEVELS[p["level"]],
            quiet=f"Quiet from {p['quiet_from']} to {p['quiet_to']}" if p["quiet_from"] else "",
        )
        for p in _book().list()
    ]


def _listed() -> list[Device]:
    return [
        Device(number=d["id"], who=d["who"], added=incidents._when(d["at"]))
        for d in alerts_device._devices().list()
    ]


class ContactsState(rx.State):
    rows: list[Row] = []
    devices: list[Device] = []
    removing: int = 0  # the contact waiting for "Yes, remove"
    problem: str = ""
    message: str = ""  # about the list
    added: str = ""  # said under the form
    saved: int = 0  # a new number empties the form; a refused entry stays to be corrected
    error: str = ""

    def load(self) -> None:
        self.removing, self.problem, self.message, self.added = 0, "", "", ""
        self._show()

    def _show(self) -> bool:
        """False when nothing may be seen or changed."""
        self.rows, self.devices = [], []
        self.error = incidents._refusal()
        if not self.error and alerts.folder() is None:
            self.error = NO_MONITOR
        if self.error:
            return False
        try:
            self.rows, self.devices = _rows(), _listed()
        except sqlite3.Error:
            self.message = "The list could not be read."
        return True

    def save(self, form: dict) -> None:
        self.problem, self.message, self.added = "", "", ""
        if not self._show():
            return
        level = str(form.get("level", LEVELS[0]))
        fields = ("name", "email", "phone", "quiet_from", "quiet_to")
        values = {name: str(form.get(name, "")) for name in fields}
        try:
            if level not in LEVELS:
                raise ValueError("choose when this person is told")
            _book().add(**values, level=LEVELS.index(level), by=alerts.me(self), at=time.time())
        except ValueError as error:
            self.problem = f"Nothing was saved: {error}."
            return
        except (OSError, sqlite3.Error):
            self.problem = "Nothing was saved: the list could not be written."
            return
        self.added = f"Added {values['name'].strip()}."
        self.saved += 1
        self._show()

    def ask_remove(self, number: int) -> None:
        self.removing, self.problem, self.message, self.added = number, "", "", ""

    def cancel(self) -> None:
        self.removing = 0

    def confirm_remove(self) -> None:
        number, self.removing = self.removing, 0
        if not self._show():
            return
        if _book().remove(int(number), alerts.me(self), time.time()):
            self.message = "Removed. To undo, add the person again."
        else:
            self.message = "That person is no longer listed."
        self._show()

    def remove_device(self, number: str) -> None:
        self.problem, self.message = "", ""
        if not self._show():
            return
        listed = alerts_device._devices()
        found = next((d for d in listed.list() if d["id"] == number), None)
        if found and listed.remove(found["endpoint"], alerts.me(self), time.time()):
            self.message = "That device will get no more alerts."
        self._show()


# -- drawing --


def _field(label: str, name: str, **extra) -> rx.Component:
    return rx.el.label(
        ui.label(label),
        rx.input(name=name, style=ui.FIELD_STYLE, **extra),
        style={"display": "block"},
    )


def _form() -> rx.Component:
    return rx.form(
        _field("Name", "name", required=True, max_length=contacts.NAME_LIMIT),
        _field("Email", "email", type="email"),
        _field("Phone (kept for people to call; nothing is sent to it)", "phone", type="tel"),
        rx.el.label(
            ui.label("When to tell them"),
            rx.el.select(
                *[rx.el.option(level, value=level) for level in LEVELS],
                name="level",
                style={
                    "width": "100%",
                    "min_height": "56px",
                    "font_size": "18px",
                    "border": f"1px solid {COLOR['line']}",
                    "border_radius": "12px",
                    "background": "white",
                    "padding": "0 8px",
                },
            ),
            style={"display": "block"},
        ),
        rx.flex(
            _field("Quiet from (optional)", "quiet_from", type="time"),
            _field("Quiet to", "quiet_to", type="time"),
            wrap="wrap",
            style={"gap": "16px"},
        ),
        rx.text(
            "In quiet hours a warning is not emailed. Something serious always is.",
            style={"color": COLOR["muted"]},
        ),
        rx.button(
            "Add contact",
            type="submit",
            style={
                "min_height": "56px",
                "font_size": "18px",
                "margin_top": "10px",
                "background": COLOR["green"],
                "color": "white",
            },
        ),
        rx.box(
            rx.cond(ContactsState.problem != "", rx.text(ContactsState.problem, weight="bold")),
            rx.cond(ContactsState.added != "", rx.text(ContactsState.added, weight="bold")),
            role="status",
            aria_live="polite",
        ),
        key=ContactsState.saved.to(str),
        on_submit=ContactsState.save,
        reset_on_submit=False,
    )


def _contact(row: rx.Var) -> rx.Component:
    return ui.card(
        rx.heading(row.name, size="4", as_="h3"),
        rx.cond(row.email != "", rx.text(row.email)),
        rx.cond(row.phone != "", rx.text(row.phone)),
        rx.text(row.level, style={"color": COLOR["muted"]}),
        rx.cond(row.quiet != "", rx.text(row.quiet, style={"color": COLOR["muted"]})),
        rx.cond(
            ContactsState.removing == row.number,
            rx.box(
                rx.text("Remove ", row.name, "? They will no longer be told.", weight="bold"),
                rx.flex(
                    ui.big_button("Yes, remove", ContactsState.confirm_remove),
                    ui.big_button("Keep", ContactsState.cancel, primary=False),
                    wrap="wrap",
                    style={"gap": "10px"},
                ),
                role="alert",
            ),
            ui.big_button(
                "Remove",
                ContactsState.ask_remove(row.number),
                primary=False,
                aria_label="Remove " + row.name.to(str),
            ),
        ),
        overflow_wrap="anywhere",
    )


def _device(device: rx.Var) -> rx.Component:
    return ui.card(
        rx.text(device.who, " — turned on ", device.added),
        ui.big_button(
            "Stop alerts to it",
            ContactsState.remove_device(device.number),
            primary=False,
            aria_label="Stop alerts to the device of " + device.who.to(str),
        ),
    )


def contacts_page() -> rx.Component:
    return ui.page(
        CONTACTS_ROUTE,
        rx.heading("Contacts", size="7", as_="h1"),
        rx.text(
            "Who is told when something is wrong. Email goes to these people.",
            style={"color": COLOR["muted"]},
        ),
        rx.cond(ContactsState.error != "", rx.text(ContactsState.error, role="alert")),
        rx.box(
            rx.cond(ContactsState.message != "", rx.text(ContactsState.message, weight="bold")),
            role="status",
            aria_live="polite",
        ),
        rx.foreach(ContactsState.rows, _contact),
        rx.cond(
            (ContactsState.rows.length() == 0) & (ContactsState.error == ""),
            rx.text("Nobody is on the list yet."),
        ),
        rx.heading("Add a person", size="5", as_="h2", style={"margin": "20px 0 4px"}),
        _form(),
        rx.heading("Devices with alerts", size="5", as_="h2", style={"margin": "24px 0 8px"}),
        rx.cond(
            ContactsState.devices.length() > 0,
            rx.foreach(ContactsState.devices, _device),
            rx.text("None yet. Turn alerts on from the Status page, on the device itself."),
        ),
        on_mount=ContactsState.load,
    )

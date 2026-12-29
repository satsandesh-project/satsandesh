"""The Compose an announcement page. Route `/announce`.

Write it (or start from a saved message), choose which circles get it, read it back, then
send. Sending goes to many
people at once and cannot be taken back, so there are always two steps: "Check
it" shows exactly what will be sent and to which circles, and only then "Send".
The request id is made when the message is checked and kept until it succeeds,
so pressing Send twice -- or retrying after a dropped connection -- posts it once.
Several chosen circles are one request each with that same id (the gateway keys a message on
the id and the circle), so a half-finished send can be retried without posting twice.
"""

from __future__ import annotations

import dataclasses
import sqlite3
import uuid

import reflex as rx

from admin_console.org import templates as store
from admin_console.org import ui
from admin_console.org.context import get_source
from admin_console.org.ui import COLOR
from admin_console.signin import session
from admin_console.source import SourceError
from contracts.chat.admin_org import (
    MAX_ANNOUNCEMENT_LENGTH,
    AdminActionKind,
    AdminAnnouncementIn,
)
from contracts.chat.circles import CircleKind

ANNOUNCE_ROUTE = "/announce"
EVERYONE = "all"
SHARED_AUTHOR = "Shared console sign-in"
# The saved messages are far down the page; what happened is said at the top.
SHOW_TOP = "window.scrollTo(0, 0)"


@dataclasses.dataclass
class Destination:
    id: str
    name: str
    member_count: int


@dataclasses.dataclass
class Template:
    name: str
    text: str
    language: str


@dataclasses.dataclass
class SentRow:
    when: str
    where: str
    length: int


class AnnounceState(rx.State):
    destinations: list[Destination] = []
    recent: list[SentRow] = []
    banner: str = ""
    banner_is_error: bool = False
    source_label: str = ""

    text: str = ""
    language: str = ""  # "" = not said; the gateway works it out
    # [EVERYONE], or the chosen circles' ids. Empty means nobody, never everyone.
    picked: list[str] = [EVERYONE]
    # Set when the message is checked; kept until it has been sent.
    request_id: str = ""

    templates: list[Template] = []
    template_name: str = ""
    # Each of these is a second press: replace a saved one, replace what is written, remove.
    pending_replace: str = ""
    pending_use: str = ""
    pending_remove: str = ""

    def _say(self, message: str, *, error: bool = False) -> None:
        self.banner = message
        self.banner_is_error = error

    def load(self) -> None:
        source = get_source()
        self.source_label = source.label
        self.pending_replace = self.pending_use = self.pending_remove = ""
        self._load_templates()
        try:
            circles = source.list_circles()
            actions = source.list_actions(limit=50)
        except SourceError as exc:
            self._say(f"Could not load the page — {exc}", error=True)
            return
        self.destinations = [
            Destination(id=c.id, name=c.name, member_count=c.member_count)
            for c in circles
            if c.kind is CircleKind.ANNOUNCEMENT
        ]
        names = {c.id: c.name for c in circles}
        self.recent = [
            SentRow(
                when=a.created_at.strftime("%d %b, %H:%M"),
                where=", ".join(
                    names.get(cid, "a circle") for cid in a.details.get("circle_ids", [])
                ),
                length=int(a.details.get("length", 0)),
            )
            for a in actions
            if a.action is AdminActionKind.ANNOUNCEMENT_PUBLISH
        ][:5]
        known = {d.id for d in self.destinations} | {EVERYONE}
        if any(p not in known for p in self.picked):  # removed meanwhile: not "everyone"
            self.picked = [p for p in self.picked if p in known]
            self.request_id = ""

    # -- composing --------------------------------------------------------------

    def set_text(self, value: str) -> None:
        self.text = value
        self.request_id = ""  # edited: this is a different message now
        self.pending_use = ""

    def set_language(self, code: str) -> None:
        self.language = "" if self.language == code else code
        self.request_id = ""

    def set_target(self, target: str) -> None:
        if target == EVERYONE:
            self.picked = [EVERYONE]
        elif any(d.id == target for d in self.destinations):
            chosen = [p for p in self.picked if p != EVERYONE]
            if target in chosen:
                chosen.remove(target)
            else:
                chosen.append(target)
            self.picked = chosen
        self.request_id = ""

    @rx.var
    def reviewing(self) -> bool:
        return self.request_id != ""

    @rx.var
    def target_words(self) -> str:
        if self.picked == [EVERYONE]:
            n = len(self.destinations)
            return f"all {n} announcement circle{'s' if n != 1 else ''}"
        return ", ".join(f"“{d.name}”" for d in self.destinations if d.id in self.picked)

    @rx.var
    def audience(self) -> int:
        everyone = self.picked == [EVERYONE]
        return sum(d.member_count for d in self.destinations if everyone or d.id in self.picked)

    @rx.var
    def several(self) -> bool:
        everyone = self.picked == [EVERYONE]
        return len(self.destinations if everyone else self.picked) > 1

    def check(self) -> None:
        if not self.text.strip():
            self._say("Please write the announcement first.", error=True)
            return
        if not self.destinations:
            self._say(
                "There is no announcement circle yet. Make one on the Circles page first.",
                error=True,
            )
            return
        if not self.picked:
            self._say("Choose who should get it.", error=True)
            return
        self.request_id = str(uuid.uuid4())
        self.banner = ""

    def edit_again(self) -> None:
        self.request_id = ""

    def _publish(self, circle_id: str | None) -> int:
        """To one circle, or to all with None. Returns how many circles got it."""
        body = AdminAnnouncementIn(
            text=self.text.strip(),
            circle_id=circle_id,
            all_circles=circle_id is None,
            client_msg_id=uuid.UUID(self.request_id),
            source_lang=self.language or None,
        )
        return len(get_source().publish_announcement(body).circle_ids)

    def send(self) -> None:
        if not self.request_id or not self.picked:
            return
        names = {d.id: d.name for d in self.destinations}
        sent, left, problem, count = [], [], "", 0
        for target in list(self.picked):
            try:
                count += self._publish(None if target == EVERYONE else target)
                sent.append(target)
            except SourceError as exc:
                # The request id is kept, so trying again cannot post twice.
                left.append(target)
                problem = str(exc)
        if left and not sent:
            self._say(f"It was not sent — {problem}", error=True)
            return
        if left:
            # Only the unsent stay chosen, so that even an edited message cannot repeat.
            self.picked = left
            self.load()
            self._say(
                f"Sent to {_quoted(sent, names)}. Not sent to {_quoted(left, names)} — "
                f"{problem} Press “Send it now” to try the rest.",
                error=True,
            )
            return
        self.text = ""
        self.request_id = ""
        self.picked = [EVERYONE]
        self.load()
        self._say(f"Sent to {count} circle{'s' if count != 1 else ''}. People will see it shortly.")

    # -- saved messages ---------------------------------------------------------

    def _load_templates(self) -> None:
        try:
            self.templates = [Template(*row) for row in store.saved()]
        except (sqlite3.Error, OSError):
            self.templates = []
            self._say("Could not read the saved messages.", error=True)

    def _keep(self, name: str, text: str, language: str, *, removed: bool) -> bool:
        me = session.sessions.get(self.router.session.client_token)
        author = me.name if me else SHARED_AUTHOR
        try:
            store.add(name, text, language, author, removed=removed)
        except (sqlite3.Error, OSError):
            self._say("Could not write to the saved messages. Nothing was changed.", error=True)
            return False
        self._load_templates()
        return True

    def _template(self, name: str) -> Template | None:
        return next((x for x in self.templates if x.name.casefold() == name.casefold()), None)

    def set_template_name(self, value: str) -> None:
        self.template_name = value
        self.pending_replace = ""

    def save_template(self):
        name, text = self.template_name.strip(), self.text.strip()
        old = self._template(name)
        if not name or len(name) > store.NAME_LIMIT:
            self._say(f"Give it a name of up to {store.NAME_LIMIT} characters.", error=True)
        elif not text or len(text) > MAX_ANNOUNCEMENT_LENGTH:
            self._say("Write the announcement first, then save it.", error=True)
        elif old is None and len(self.templates) >= store.MOST:
            self._say(f"There are {store.MOST} saved messages. Remove one first.", error=True)
        elif old is not None and self.pending_replace != name:
            self.pending_replace = name
            self._say(
                f"There is already a saved message called “{old.name}”. "
                "Press Save again to replace it.",
                error=True,
            )
        elif self._keep(name, text, self.language, removed=False):
            self.template_name = self.pending_replace = ""
            self._say(f"Saved as “{name}”. It has not been sent.")
        return rx.call_script(SHOW_TOP)

    def use_template(self, name: str):
        found = self._template(name)
        if found is None:
            return
        written = self.text.strip()
        if written and written != found.text and self.pending_use != name:
            self.pending_use = name
            self._say(
                f"This replaces what you have written. Press “Use” on “{found.name}” again.",
                error=True,
            )
            return rx.call_script(SHOW_TOP)
        self.set_text(found.text)
        self.language = found.language
        self._say(f"“{found.name}” is in the box. Change it if you need to, then check it.")
        return rx.call_script(SHOW_TOP)

    def ask_remove_template(self, name: str) -> None:
        self.pending_remove = name

    def keep_template(self) -> None:
        self.pending_remove = ""

    def remove_template(self) -> None:
        found = self._template(self.pending_remove) if self.pending_remove else None
        self.pending_remove = ""
        if found and self._keep(found.name, found.text, found.language, removed=True):
            self._say(f"“{found.name}” was removed from the saved messages.")


def _quoted(ids: list[str], names: dict[str, str]) -> str:
    return ", ".join(f"“{names.get(i, 'all circles')}”" for i in ids)


# --- the page --------------------------------------------------------------------------------
def _target_button(label, value) -> rx.Component:
    return rx.button(
        label,
        on_click=AnnounceState.set_target(value),
        custom_attrs=ui.toggle_attrs(AnnounceState.picked.contains(value)),
        style={
            "min_height": "56px",
            "font_size": "18px",
            "font_weight": "700",
            "border_radius": "12px",
            "cursor": "pointer",
            "background": rx.cond(
                AnnounceState.picked.contains(value), COLOR["green"], COLOR["card"]
            ),
            "color": rx.cond(AnnounceState.picked.contains(value), "white", COLOR["green"]),
            "border": f"2px solid {COLOR['green']}",
        },
    )


def _destination_button(d: Destination) -> rx.Component:
    return _target_button(d.name, d.id)


def _compose() -> rx.Component:
    return ui.card(
        rx.heading("Write an announcement", size="5"),
        ui.label("What do you want to say?"),
        rx.text_area(
            placeholder="For example: Satsang moves to 6 pm this Sunday.",
            value=AnnounceState.text,
            on_change=AnnounceState.set_text,
            aria_label="The announcement",
            style={**ui.FIELD_STYLE, "min_height": "160px", "font_size": "20px", "padding": "12px"},
        ),
        rx.text(
            "People read and hear it in their own language — you only write it once.",
            style={"color": COLOR["muted"], "margin_top": "6px"},
        ),
        ui.label("Who should get it? You can choose more than one circle."),
        rx.flex(
            _target_button("Everyone", EVERYONE),
            rx.foreach(AnnounceState.destinations, _destination_button),
            gap="12px",
            wrap="wrap",
        ),
        ui.label("Language you wrote it in (if you are sure)"),
        ui.language_picker(AnnounceState.language, AnnounceState.set_language),
        rx.box(ui.big_button("Check it", AnnounceState.check), margin_top="20px"),
        ui.label("Keep these words to use again"),
        ui.text_field(
            "Name, for example: Sunday satsang",
            AnnounceState.template_name,
            AnnounceState.set_template_name,
            aria_label="Name for the saved message",
        ),
        rx.box(
            ui.big_button("Save", AnnounceState.save_template, primary=False), margin_top="10px"
        ),
    )


def _template_line(row: Template) -> rx.Component:
    return rx.box(
        rx.text(row.name, style={"font_weight": "700"}),
        rx.text(row.text, style={"white_space": "pre-wrap", "color": COLOR["muted"]}),
        rx.flex(
            ui.big_button(
                "Use",
                AnnounceState.use_template(row.name),
                primary=False,
                aria_label="Use " + row.name,
            ),
            rx.cond(
                AnnounceState.pending_remove == row.name,
                rx.flex(
                    ui.big_button(
                        "Yes, remove it",
                        AnnounceState.remove_template,
                        aria_label="Yes, remove " + row.name,
                    ),
                    ui.big_button(
                        "No, keep it",
                        AnnounceState.keep_template,
                        primary=False,
                        aria_label="No, keep " + row.name,
                    ),
                    wrap="wrap",
                    style={"gap": "10px"},
                ),
                ui.big_button(
                    "Remove",
                    AnnounceState.ask_remove_template(row.name),
                    primary=False,
                    aria_label="Remove " + row.name,
                ),
            ),
            wrap="wrap",
            style={"gap": "10px", "margin_top": "8px"},
        ),
        style={
            "padding": "12px 0",
            "border_bottom": f"1px solid {COLOR['line']}",
            "overflow_wrap": "anywhere",
        },
    )


def _templates() -> rx.Component:
    return ui.card(
        rx.heading("Saved messages", size="5"),
        rx.cond(
            AnnounceState.templates.length() > 0,
            rx.foreach(AnnounceState.templates, _template_line),
            rx.text("None yet.", style={"color": COLOR["muted"]}),
        ),
    )


def _review() -> rx.Component:
    return ui.card(
        rx.heading("Please check before sending", size="5"),
        rx.text(
            "It goes to ",
            rx.text.strong(AnnounceState.target_words),
            " — about ",
            rx.text.strong(AnnounceState.audience),
            " people. This cannot be taken back.",
            style={"margin": "8px 0 12px"},
        ),
        rx.cond(
            AnnounceState.several,
            rx.text(
                "Someone in more than one of these gets it once in each.",
                style={"margin_bottom": "12px"},
            ),
        ),
        rx.box(
            AnnounceState.text,
            style={
                "padding": "16px",
                "background": COLOR["gold_tint"],
                "border_radius": "12px",
                "font_size": "20px",
                "white_space": "pre-wrap",
            },
        ),
        rx.flex(
            ui.big_button("Send it now", AnnounceState.send),
            ui.big_button("Go back and change it", AnnounceState.edit_again, primary=False),
            gap="12px",
            wrap="wrap",
            style={"margin_top": "20px"},
        ),
        style={"border": f"2px solid {COLOR['saffron']}"},
    )


def _sent_line(row: SentRow) -> rx.Component:
    return rx.flex(
        rx.text(row.when, style={"min_width": "120px", "color": COLOR["muted"]}),
        rx.text("to " + row.where),
        gap="12px",
        wrap="wrap",
        style={"padding": "8px 0", "border_bottom": f"1px solid {COLOR['line']}"},
    )


def announce_page() -> rx.Component:
    return ui.page(
        ANNOUNCE_ROUTE,
        ui.heading("Announcements", "Send a message to the announcement circles."),
        ui.banner(AnnounceState.banner, AnnounceState.banner_is_error),
        rx.cond(AnnounceState.reviewing, _review(), rx.box(_compose(), _templates())),
        ui.card(
            rx.heading("Sent recently", size="5"),
            rx.cond(
                AnnounceState.recent.length() > 0,
                rx.foreach(AnnounceState.recent, _sent_line),
                rx.text("Nothing sent yet.", style={"color": COLOR["muted"]}),
            ),
        ),
        rx.text(AnnounceState.source_label, style={"color": COLOR["muted"], "font_size": "14px"}),
        on_mount=AnnounceState.load,
    )

"""The Circles page: see every circle, make one, rename one, and manage who is
in it. Route `/circles`.

A circle is either a "group" (anyone in it can post) or an "announcement" circle
(only moderators and admins post, everyone reads). The kind is chosen when the
circle is made and cannot be changed afterwards: switching a circle that already
has messages would change who may post in it. Removing someone from a circle
only removes them from that circle -- they stay in the community. It takes a
typed word (admin_console/confirm.py) and the last removal can be undone.
"""

from __future__ import annotations

import dataclasses

import reflex as rx

from admin_console import confirm
from admin_console.org import ui
from admin_console.org.context import get_source
from admin_console.org.ui import COLOR
from admin_console.source import SourceError
from contracts.chat.admin_org import AdminCircleCreate
from contracts.chat.circles import CircleKind, MembershipRole

CIRCLES_ROUTE = "/circles"
BULK_ROUTE = "/circles/bulk"
MEMBER_ROLES = [role.value for role in MembershipRole]
REMOVE_WORD = "remove"
KIND_WORDS = {
    "group": "Group — everyone can post",
    "announcement": "Announcements — only moderators and admins post",
}


@dataclasses.dataclass
class CircleRow:
    id: str
    name: str
    kind: str
    kind_words: str
    member_count: int


@dataclasses.dataclass
class MemberRow:
    user_id: str
    name: str
    role: str


@dataclasses.dataclass
class Candidate:
    id: str
    name: str


def _circle_row(c) -> CircleRow:
    return CircleRow(
        id=c.id,
        name=c.name,
        kind=c.kind.value,
        kind_words=KIND_WORDS[c.kind.value],
        member_count=c.member_count,
    )


class CirclesState(rx.State):
    circles: list[CircleRow] = []
    banner: str = ""
    banner_is_error: bool = False
    source_label: str = ""

    new_name: str = ""
    new_kind: str = "group"

    selected_id: str = ""
    selected_name: str = ""
    rename_text: str = ""
    members: list[MemberRow] = []
    candidates: list[Candidate] = []
    add_user_id: str = ""
    add_role: str = "member"
    # Removal: the first click only asks; the second needs the typed word.
    pending_remove_id: str = ""
    remove_preview: list[str] = []
    confirm_text: str = ""
    confirm_problem: str = ""
    # The last removal, kept while this page is open so it can be undone.
    undo_label: str = ""
    undo_circle_id: str = ""
    undo_circle_name: str = ""
    undo_user_id: str = ""
    undo_name: str = ""
    undo_role: str = ""

    def _say(self, message: str, *, error: bool = False) -> None:
        self.banner = message
        self.banner_is_error = error

    def open_page(self) -> None:
        self.cancel_remove()
        self._forget_undo()
        self.banner, self.banner_is_error = "", False
        self.load()

    def load(self) -> None:
        source = get_source()
        self.source_label = source.label
        try:
            circles = source.list_circles()
        except SourceError as exc:
            self._say(f"Could not load the circles — {exc}", error=True)
            return
        self.circles = [_circle_row(c) for c in circles]
        if self.selected_id:
            if any(c.id == self.selected_id for c in self.circles):
                self._load_members()
            else:  # it was removed elsewhere while open here
                self._close()

    def _close(self) -> None:
        self.selected_id = ""
        self.selected_name = ""
        self.rename_text = ""
        self.members = []
        self.candidates = []
        self.add_user_id = ""
        self.cancel_remove()

    def _load_members(self) -> None:
        source = get_source()
        try:
            members = source.list_members(self.selected_id)
            users = source.list_users()
        except SourceError as exc:
            self._say(f"Could not load this circle's members — {exc}", error=True)
            return
        self.members = [
            MemberRow(user_id=m.user_id, name=m.name, role=m.role.value) for m in members
        ]
        in_circle = {m.user_id for m in members}
        self.candidates = [Candidate(id=u.id, name=u.name) for u in users if u.id not in in_circle]
        if self.add_user_id and all(c.id != self.add_user_id for c in self.candidates):
            self.add_user_id = ""

    # -- making a circle --------------------------------------------------------

    def set_new_name(self, value: str) -> None:
        self.new_name = value

    def set_new_kind(self, kind: str) -> None:
        self.new_kind = kind

    def create_circle(self) -> None:
        name = self.new_name.strip()
        if not name:
            self._say("Please type a name for the circle first.", error=True)
            return
        try:
            created = get_source().create_circle(
                AdminCircleCreate(name=name, kind=CircleKind(self.new_kind))
            )
        except SourceError as exc:
            self._say(f"The circle was not made — {exc}", error=True)
            return
        self.new_name = ""
        self._say(f"“{created.name}” has been made. Open it to add people.")
        self.load()

    # -- one circle ---------------------------------------------------------------

    def open_circle(self, circle_id: str) -> None:
        row = next((c for c in self.circles if c.id == circle_id), None)
        if row is None:
            return
        self.selected_id = circle_id
        self.selected_name = row.name
        self.rename_text = row.name
        self.cancel_remove()
        self.add_user_id = ""
        self.banner = ""
        self._load_members()

    def close_circle(self) -> None:
        self._close()

    def note_copied(self) -> None:
        # The copy itself happens in the browser (rx.set_clipboard); this only says so, because a
        # copy with no visible result leaves the volunteer unsure whether anything happened.
        self._say(
            f"The ID of “{self.selected_name}” is copied. Send it to the people you want in this "
            "circle; in the app they open Satsang, tap Join a circle and paste it."
        )

    def set_rename_text(self, value: str) -> None:
        self.rename_text = value

    def rename(self) -> None:
        name = self.rename_text.strip()
        if not name:
            self._say("The circle needs a name.", error=True)
            return
        try:
            renamed = get_source().rename_circle(self.selected_id, name)
        except SourceError as exc:
            self._say(f"The circle was not renamed — {exc}", error=True)
            return
        self.selected_name = renamed.name
        self._say(f"Renamed to “{renamed.name}”.")
        self.load()

    # -- people in it ---------------------------------------------------------------

    def set_add_user(self, user_id: str) -> None:
        self.add_user_id = user_id

    def set_add_role(self, role: str) -> None:
        self.add_role = role

    def add_member(self) -> None:
        if not self.add_user_id:
            self._say("Choose who to add first.", error=True)
            return
        try:
            member = get_source().add_member(
                self.selected_id, self.add_user_id, MembershipRole(self.add_role)
            )
        except SourceError as exc:
            self._say(f"They were not added — {exc}", error=True)
            return
        self.add_user_id = ""
        self._say(f"{member.name} is now in “{self.selected_name}”.")
        self.load()

    def change_member_role(self, user_id: str, role: str) -> None:
        try:
            member = get_source().set_member_role(self.selected_id, user_id, MembershipRole(role))
        except SourceError as exc:
            self._say(f"The role was not changed — {exc}", error=True)
            self.load()
            return
        self._say(f"{member.name} is now {member.role.value} in this circle.")
        self.load()

    def ask_remove(self, user_id: str) -> None:
        member = next((m for m in self.members if m.user_id == user_id), None)
        if member is None:
            return
        self.cancel_remove()
        self.pending_remove_id = user_id
        left = len(self.members) - 1
        lines = [
            f"{member.name} will be taken out of “{self.selected_name}” and will stop "
            "receiving its messages.",
            f"{left} {'person' if left == 1 else 'people'} will be left in the circle.",
        ]
        if member.role != MembershipRole.MEMBER.value:
            lines.append(f"{member.name} is a {member.role} of this circle.")
        lines.append("They will stay in the community, and you can undo this.")
        self.remove_preview = lines

    def cancel_remove(self) -> None:
        self.pending_remove_id = ""
        self.remove_preview = []
        self.confirm_text = ""
        self.confirm_problem = ""

    def set_confirm_text(self, value: str) -> None:
        self.confirm_text = value
        self.confirm_problem = ""

    def confirm_remove(self):
        user_id = self.pending_remove_id
        member = next((m for m in self.members if m.user_id == user_id), None)
        if member is None:
            self.cancel_remove()
            return
        if not confirm.matches(self.confirm_text, REMOVE_WORD):
            self.confirm_problem = confirm.hint(REMOVE_WORD)
            return
        self.cancel_remove()
        try:
            get_source().remove_member(self.selected_id, user_id)
        except SourceError as exc:
            self._say(f"{member.name} was not removed — {exc}", error=True)
            self.load()
            return
        self.undo_circle_id, self.undo_circle_name = self.selected_id, self.selected_name
        self.undo_user_id, self.undo_name, self.undo_role = user_id, member.name, member.role
        self.undo_label = f"Put {member.name} back in “{self.selected_name}”"
        self._say(
            f"{member.name} was taken out of “{self.selected_name}”. "
            "They are still a member of the community."
        )
        self.load()
        # The message and undo are at the top. Scrolling to their box instead happens before
        # they are drawn, and the browser then keeps the old view.
        return rx.call_script("window.scrollTo(0, 0)")

    def _forget_undo(self) -> None:
        self.undo_label = ""
        self.undo_circle_id = self.undo_circle_name = ""
        self.undo_user_id = self.undo_name = self.undo_role = ""

    def undo_remove(self) -> None:
        if not self.undo_user_id:
            return
        try:
            member = get_source().add_member(
                self.undo_circle_id, self.undo_user_id, MembershipRole(self.undo_role)
            )
        except SourceError as exc:
            # Kept, so it can be tried again.
            self._say(f"{self.undo_name} was not put back — {exc}", error=True)
            return
        # Adding someone already there changes nothing, so another admin's role may stand.
        if member.role.value != self.undo_role:
            self._say(
                f"{self.undo_name} is already back in “{self.undo_circle_name}” as "
                f"{member.role.value}, not {self.undo_role}. Change the role if needed.",
                error=True,
            )
        else:
            self._say(f"{self.undo_name} is back in “{self.undo_circle_name}”.")
        self._forget_undo()
        self.load()


# --- the page --------------------------------------------------------------------------------
def _kind_buttons() -> rx.Component:
    def one(kind: str) -> rx.Component:
        return rx.button(
            KIND_WORDS[kind],
            on_click=CirclesState.set_new_kind(kind),
            custom_attrs=ui.toggle_attrs(CirclesState.new_kind == kind),
            style={
                # Radix fixes a button's height; "auto" lets the longer label wrap inside its
                # border instead of spilling over it. The 220px basis stacks the two on a phone.
                "height": "auto",
                "min_height": "64px",
                "padding": "12px 16px",
                "white_space": "normal",
                "line_height": "1.3",
                "flex": "1 1 220px",
                "font_size": "17px",
                "font_weight": "700",
                "border_radius": "12px",
                "cursor": "pointer",
                "background": rx.cond(CirclesState.new_kind == kind, COLOR["green"], COLOR["card"]),
                "color": rx.cond(CirclesState.new_kind == kind, "white", COLOR["green"]),
                "border": f"2px solid {COLOR['green']}",
            },
        )

    return rx.flex(one("group"), one("announcement"), gap="12px", wrap="wrap", width="100%")


def _circle_line(row: CircleRow) -> rx.Component:
    return rx.flex(
        rx.box(
            rx.text(row.name, style={"font_weight": "700"}),
            rx.text(
                row.kind_words,
                style={"color": COLOR["muted"], "font_size": "16px"},
            ),
            style={"flex": "1", "min_width": "200px"},
        ),
        rx.text(row.member_count.to_string() + " people", style={"min_width": "100px"}),
        ui.big_button(
            "Open",
            CirclesState.open_circle(row.id),
            primary=False,
            aria_label="Open " + row.name,
        ),
        gap="12px",
        align="center",
        wrap="wrap",
        style={"padding": "12px 0", "border_bottom": f"1px solid {COLOR['line']}"},
    )


def _member_line(row: MemberRow) -> rx.Component:
    return rx.flex(
        rx.text(row.name, style={"font_weight": "700", "flex": "1", "min_width": "160px"}),
        ui.select(
            MEMBER_ROLES,
            row.role,
            lambda role: CirclesState.change_member_role(row.user_id, role),
            "Role of " + row.name + " in this circle",
        ),
        rx.cond(
            CirclesState.pending_remove_id == row.user_id,
            confirm.panel(
                lines=CirclesState.remove_preview,
                word=REMOVE_WORD,
                value=CirclesState.confirm_text,
                on_type=CirclesState.set_confirm_text,
                problem=CirclesState.confirm_problem,
                confirm_label="Take them out",
                on_confirm=CirclesState.confirm_remove,
                on_cancel=CirclesState.cancel_remove,
                subject=row.name,
            ),
            ui.big_button(
                "Remove",
                CirclesState.ask_remove(row.user_id),
                primary=False,
                aria_label="Remove " + row.name + " from this circle",
            ),
        ),
        gap="12px",
        align="center",
        wrap="wrap",
        style={"padding": "12px 0", "border_bottom": f"1px solid {COLOR['line']}"},
    )


def _add_person() -> rx.Component:
    return rx.box(
        ui.label("Add someone to this circle"),
        rx.cond(
            CirclesState.candidates.length() > 0,
            rx.flex(
                rx.select.root(
                    rx.select.trigger(
                        placeholder="Choose a person",
                        aria_label="Person to add",
                        style=ui.SELECT_TRIGGER_STYLE,
                    ),
                    rx.select.content(
                        rx.foreach(
                            CirclesState.candidates,
                            lambda c: rx.select.item(c.name, value=c.id),
                        )
                    ),
                    value=CirclesState.add_user_id,
                    on_change=CirclesState.set_add_user,
                    size="3",
                ),
                ui.select(
                    MEMBER_ROLES,
                    CirclesState.add_role,
                    CirclesState.set_add_role,
                    "Role in this circle",
                ),
                ui.big_button("Add", CirclesState.add_member),
                gap="12px",
                align="center",
                wrap="wrap",
            ),
            rx.text("Everyone is already in this circle.", style={"color": COLOR["muted"]}),
        ),
    )


def _share_circle() -> rx.Component:
    """The circle's ID, for people to join it themselves from the app ("Join a circle", which
    calls POST /circles/{id}/join). An admin-made circle has no members to read the ID from in
    the app, so without this nobody could see it."""
    return rx.box(
        ui.label("Share this circle"),
        rx.text(
            "People can join from the SatSandesh app: Satsang tab, then Join a circle, then "
            "paste this ID.",
            style={"color": COLOR["muted"], "margin_bottom": "8px"},
        ),
        rx.flex(
            rx.input(
                value=CirclesState.selected_id,
                read_only=True,
                aria_label="Circle ID of " + CirclesState.selected_name,
                style={
                    **ui.FIELD_STYLE,
                    "flex": "1",
                    "min_width": "260px",
                    "font_family": "ui-monospace, Consolas, Menlo, monospace",
                    # The whole 36-character ID must stay visible on a phone, not only copyable.
                    "font_size": "clamp(11px, 3.2vw, 16px)",
                },
            ),
            ui.big_button(
                "Copy ID",
                [rx.set_clipboard(CirclesState.selected_id), CirclesState.note_copied],
                primary=False,
                aria_label="Copy the circle ID of " + CirclesState.selected_name,
            ),
            gap="12px",
            wrap="wrap",
            align="center",
        ),
        rx.text(
            "Anyone who has this ID can join this circle, now or later, and the ID cannot be "
            "changed. Send it only to the people you want in it.",
            style={"color": COLOR["muted"], "font_size": "15px", "margin_top": "8px"},
        ),
    )


def _open_circle() -> rx.Component:
    return rx.cond(
        CirclesState.selected_id != "",
        ui.card(
            rx.flex(
                rx.heading(CirclesState.selected_name, size="6", style={"color": COLOR["green"]}),
                rx.spacer(),
                ui.big_button("Close", CirclesState.close_circle, primary=False),
                align="center",
            ),
            ui.label("Rename"),
            rx.flex(
                rx.box(
                    ui.text_field(
                        "Circle name",
                        CirclesState.rename_text,
                        CirclesState.set_rename_text,
                        aria_label="New name for this circle",
                    ),
                    style={"flex": "1", "min_width": "220px"},
                ),
                ui.big_button("Save name", CirclesState.rename),
                gap="12px",
                wrap="wrap",
            ),
            _share_circle(),
            ui.label("People in this circle"),
            rx.cond(
                CirclesState.members.length() > 0,
                rx.foreach(CirclesState.members, _member_line),
                rx.text("No one is in this circle yet.", style={"color": COLOR["muted"]}),
            ),
            _add_person(),
            style={"border": f"2px solid {COLOR['green']}"},
        ),
        rx.fragment(),
    )


def circles_page() -> rx.Component:
    return ui.page(
        CIRCLES_ROUTE,
        ui.heading("Circles", "Groups of people who talk together, and announcement circles."),
        rx.box(
            ui.banner(CirclesState.banner, CirclesState.banner_is_error),
            rx.cond(
                CirclesState.undo_label != "",
                rx.box(
                    ui.big_button(CirclesState.undo_label, CirclesState.undo_remove, primary=False),
                    style={
                        "margin_bottom": "16px",
                        # A long name wraps inside the button, also on a phone.
                        "& button": {"height": "fit-content", "white_space": "normal"},
                    },
                ),
                rx.fragment(),
            ),
        ),
        rx.link(
            "Change many people at once, or merge circles",
            href=BULK_ROUTE,
            style={"color": COLOR["green"], "display": "inline-block", "margin_bottom": "16px"},
        ),
        ui.columns(
            rx.box(
                _open_circle(),
                ui.card(
                    rx.heading("All circles", size="5"),
                    rx.cond(
                        CirclesState.circles.length() > 0,
                        rx.foreach(CirclesState.circles, _circle_line),
                        rx.text("No circles yet.", style={"color": COLOR["muted"]}),
                    ),
                ),
            ),
            ui.card(
                rx.heading("Make a new circle", size="5"),
                ui.label("Name"),
                ui.text_field(
                    "Example: Evening Satsang",
                    CirclesState.new_name,
                    CirclesState.set_new_name,
                    aria_label="Name of the new circle",
                ),
                ui.label("What kind"),
                _kind_buttons(),
                rx.text(
                    "You cannot change the kind later.",
                    style={"color": COLOR["muted"], "margin_top": "6px"},
                ),
                rx.box(
                    ui.big_button("Make this circle", CirclesState.create_circle), margin_top="20px"
                ),
            ),
        ),
        rx.text(CirclesState.source_label, style={"color": COLOR["muted"], "font_size": "14px"}),
        on_mount=CirclesState.open_page,
        two_up=True,
    )

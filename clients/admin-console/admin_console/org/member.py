"""One member. Route `/members/<id>`: who they are, their circles, what admins have done for
them, their role, and a code to sign in a new phone.

No message of theirs is here: messages are private, and the gateway gives an admin no way to
read them. The role and the sign-in code are the Members page's own actions, so they ask for
the passphrase exactly as they do there.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import reflex as rx

from admin_console import audit
from admin_console.org import ui
from admin_console.org.context import get_source
from admin_console.org.members import MEMBERS_ROUTE, ROLES, MembersState, claim_box
from admin_console.org.ui import COLOR
from admin_console.source import SourceError

MEMBER_ROUTE = "/members/[person_id]"
HISTORY_LIMIT = 20


@dataclasses.dataclass
class InCircle:
    name: str
    role: str


def _day(when: datetime) -> str:
    local = (when if when.tzinfo else when.replace(tzinfo=UTC)).astimezone(audit.ZONE)
    return f"{local.day} {local:%B %Y}"


class MemberState(rx.State):
    person: str = ""
    name: str = ""
    language: str = ""
    language_code: str = ""
    role: str = ""
    joined: str = ""
    circles: list[InCircle] = []
    circles_note: str = ""
    history: list[str] = []
    history_note: str = ""
    problem: str = ""

    def open_page(self) -> None:
        self.show(str(getattr(self, "person_id", "")))

    def refresh(self) -> None:
        self.show(self.person)

    def show(self, person_id: str) -> None:
        # Cleared first: nothing of the last person may stay under another's name.
        self.person, self.name, self.language, self.language_code = person_id, "", "", ""
        self.role, self.joined, self.problem = "", "", ""
        self.circles, self.circles_note, self.history, self.history_note = [], "", [], ""
        source = get_source()
        try:
            users = source.list_users()
        except SourceError as exc:
            self.problem = f"Could not open this page — {exc}"
            return
        found = next((u for u in users if u.id == person_id), None)
        if found is None:
            self.problem = "There is no member here."
            return
        self.name, self.role = found.name, found.role.value
        self.language = ui.language_name(found.preferred_language)
        self.language_code = found.preferred_language
        self.joined = _day(found.created_at)
        names = {u.id: u.name for u in users}
        circle_names = self._load_circles(source)
        self._load_history(source, names, circle_names)

    def _load_circles(self, source) -> dict[str, str]:
        names: dict[str, str] = {}
        found = []
        try:
            circles = source.list_circles()
            names = {c.id: c.name for c in circles}
            for circle in circles:
                if circle.member_count:
                    for m in source.list_members(circle.id):
                        if m.user_id == self.person:
                            found.append(InCircle(circle.name, m.role.value))
        except SourceError as exc:
            # A part of the list would read as all of it.
            self.circles_note = f"Could not see their circles — {exc}"
            return names
        self.circles = found
        self.circles_note = "" if found else "Not in any circle."
        return names

    def _load_history(self, source, people: dict, circles: dict) -> None:
        try:
            entries, complete = source.list_all_actions()
        except SourceError as exc:
            self.history_note = f"Could not read the history — {exc}"
            return
        theirs = [
            e
            for e in entries
            if (e.target_type == "user" and e.target_id == self.person)
            or e.details.get("user_id") == self.person
        ]
        for entry in theirs[:HISTORY_LIMIT]:
            row = audit.to_row(entry, people, circles)
            what = f"{row.what}: {row.target}" if entry.target_type == "circle" else row.what
            change = f" ({row.change})" if row.change else ""
            self.history.append(f"{row.when}, {row.who}: {what}{change}")
        if len(theirs) > HISTORY_LIMIT:
            self.history_note = f"The newest {HISTORY_LIMIT} are shown. The Audit log has all."
        elif not complete:
            self.history_note = "Only the newest part of the log could be read."
        elif not theirs:
            self.history_note = "No admin has changed anything about them."


# -- drawing --


def _section(title: str, *children: rx.Component) -> rx.Component:
    return ui.card(rx.heading(title, size="5", as_="h2"), *children, overflow_wrap="anywhere")


def _about() -> rx.Component:
    return _section(
        "About",
        rx.text(
            "Reads and listens in ",
            rx.el.span(MemberState.language, custom_attrs={"lang": MemberState.language_code}),
        ),
        rx.text("Joined ", MemberState.joined),
        ui.label("Role"),
        ui.select(
            ROLES,
            MemberState.role,
            lambda role: [MembersState.change_role(MemberState.person, role), MemberState.refresh],
            "Role of " + MemberState.name,
        ),
        rx.text("Their messages are private and are not shown here.", style={"margin_top": "10px"}),
    )


def _phone() -> rx.Component:
    return _section(
        "A new or lost phone",
        rx.text(
            "A sign-in code signs in the phone that opens it. It does not sign out the old "
            "phone: the server cannot do that yet."
        ),
        ui.big_button("Sign in a phone", MembersState.show_claim(MemberState.person)),
    )


def member_page() -> rx.Component:
    return ui.page(
        MEMBERS_ROUTE,
        rx.link("Back to Members", href=MEMBERS_ROUTE, style={"color": COLOR["green"]}),
        rx.heading(MemberState.name, size="7", as_="h1", style={"overflow_wrap": "anywhere"}),
        ui.banner(
            rx.cond(MemberState.problem != "", MemberState.problem, MembersState.banner),
            (MemberState.problem != "") | MembersState.banner_is_error,
        ),
        claim_box(),
        rx.cond(
            MemberState.name != "",
            rx.box(
                _about(),
                _section(
                    "Circles",
                    rx.foreach(MemberState.circles, lambda c: rx.text(c.name, " — ", c.role)),
                    rx.cond(MemberState.circles_note != "", rx.text(MemberState.circles_note)),
                    rx.link(
                        "Change on the Circles page",
                        href="/circles",
                        style={"color": COLOR["green"]},
                    ),
                ),
                _phone(),
                _section(
                    "What admins have changed",
                    rx.foreach(MemberState.history, lambda line: rx.text(line)),
                    rx.cond(MemberState.history_note != "", rx.text(MemberState.history_note)),
                ),
            ),
        ),
        # MembersState first: it hides any code left from before and reads the names.
        on_mount=[MembersState.open_page, MemberState.open_page],
    )

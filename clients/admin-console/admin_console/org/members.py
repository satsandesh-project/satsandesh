"""The Members page: add a person, see everyone, change a role. Route `/members`.

"Add a person" is the whole point of this feature -- an admin onboards a new
member from here, never from the database. It creates the person and puts them
in the circles ticked.

Signing someone in on their phone is the "Sign-in QR" button beside their name:
a single-use claim (`POST /admin/users/{id}/claim`, contracts/chat/claims.py),
drawn as a QR of `<elder app>/claim#claim=<code>`. The code works once, for 7 days,
and a new one cancels the old; the console keeps it only while the QR is on
screen (hidden, or the page opened again, and it is gone) and never puts it in a
message. The app's address comes from `CONSOLE_ELDER_APP_URL`; without it no code
is made, because a QR that opens nothing would still be a live code.

The 30-day session token the gateway hands back when it creates a person
(`access_token` on `POST /admin/users`) is still dropped unseen: a QR of that
would be a password on paper.
"""

from __future__ import annotations

import dataclasses
import os
import unicodedata

import reflex as rx

from admin_console.org import ui
from admin_console.org.context import get_source
from admin_console.org.ui import COLOR
from admin_console.source import SourceError
from contracts.chat.admin_org import AdminUserCreate, SiteRole

MEMBERS_ROUTE = "/members"
APP_URL_ENV = "CONSOLE_ELDER_APP_URL"
SIGN_IN_NEXT = "To sign them in on their phone, press Sign-in QR next to their name under Everyone."
# The QR box sits at the top of the page and its button far down the list; without a scroll the
# press would appear to do nothing (measured: the QR landed 1,000-1,300 px above the screen).
CLAIM_BOX_ID = "sign-in-qr"


def elder_app_url() -> str:
    """The elder app's address for the QR's link (no trailing slash), or "" if it is not set or
    is not an http(s) address -- a QR must open the app, nothing else."""
    url = os.environ.get(APP_URL_ENV, "").strip().rstrip("/")
    return url if url.startswith(("https://", "http://")) else ""


ROLES = [role.value for role in SiteRole]
ANY = "any"  # a filter that is not narrowing anything
PAGE = 50  # names drawn at a time


def _fold(text: str) -> str:
    """So that capitals, and the two ways of typing an accented letter, do not matter."""
    return unicodedata.normalize("NFC", text).casefold()


@dataclasses.dataclass
class Option:
    value: str
    label: str


@dataclasses.dataclass
class UserRow:
    id: str
    name: str
    language: str
    language_code: str
    role: str


@dataclasses.dataclass
class CircleChoice:
    id: str
    name: str
    kind: str
    ticked: bool


class MembersState(rx.State):
    users: list[UserRow] = []
    circles: list[CircleChoice] = []
    banner: str = ""
    banner_is_error: bool = False
    source_label: str = ""

    query: str = ""
    filter_role: str = ANY
    filter_language: str = ANY
    filter_circle: str = ANY
    circle_member_ids: list[str] = []
    limit: int = PAGE

    form_name: str = ""
    form_language: str = "te"
    form_role: str = "elder"

    # The sign-in QR on screen, if any. The code lives only inside claim_link, and only until
    # hidden or the page is opened again.
    claim_user_id: str = ""
    claim_name: str = ""
    claim_link: str = ""
    claim_qr: str = ""
    claim_until: str = ""

    def _say(self, message: str, *, error: bool = False) -> None:
        self.banner = message
        self.banner_is_error = error

    # -- finding someone ----------------------------------------------------------
    # The whole list is already here (the gateway has no search), so it is narrowed here. None
    # of this goes into the page's address: names do not belong in a server's request log.

    def _matching(self) -> list[UserRow]:
        needle = _fold(self.query.strip())
        in_circle = set(self.circle_member_ids)
        return [
            u
            for u in self.users
            if needle in _fold(u.name)
            and self.filter_role in (ANY, u.role)
            and self.filter_language in (ANY, u.language_code)
            and (self.filter_circle == ANY or u.id in in_circle)
        ]

    @rx.var
    def shown(self) -> list[UserRow]:
        return self._matching()[: self.limit]

    @rx.var
    def hidden(self) -> int:
        return max(0, len(self._matching()) - self.limit)

    @rx.var
    def filtering(self) -> bool:
        chosen = (self.filter_role, self.filter_language, self.filter_circle)
        return bool(self.query.strip()) or any(value != ANY for value in chosen)

    @rx.var
    def found(self) -> str:
        total = len(self.users)
        people = "person" if total == 1 else "people"
        matching = len(self._matching())
        return f"{total} {people}" if matching == total else f"{matching} of {total} {people}"

    @rx.var
    def announced(self) -> str:
        """The count, for a screen reader, once someone is narrowing the list."""
        return f"Showing {self.found}." if self.filtering else ""

    @rx.var
    def language_options(self) -> list[Option]:
        codes = sorted({u.language_code for u in self.users})
        return [Option(code, ui.language_name(code)) for code in codes]

    def set_query(self, value: str) -> None:
        self.query, self.limit = value, PAGE

    def set_filter_role(self, value: str) -> None:
        self.filter_role, self.limit = value, PAGE

    def set_filter_language(self, value: str) -> None:
        self.filter_language, self.limit = value, PAGE

    def set_filter_circle(self, value: str) -> None:
        self.limit = PAGE
        # The value comes from the browser, so it must be a circle that is listed.
        self.filter_circle = value if any(c.id == value for c in self.circles) else ANY
        self.banner = ""
        self._read_circle()

    def _read_circle(self) -> None:
        self.circle_member_ids = []
        if self.filter_circle == ANY:
            return
        try:
            found = get_source().list_members(self.filter_circle)
        except SourceError as exc:
            # An empty list would say the circle has nobody in it.
            self.filter_circle = ANY
            self._say(f"Could not see who is in that circle — {exc}", error=True)
            return
        self.circle_member_ids = [m.user_id for m in found]

    def clear_filters(self) -> None:
        self.query, self.limit, self.circle_member_ids = "", PAGE, []
        self.filter_role = self.filter_language = self.filter_circle = ANY

    def show_more(self) -> None:
        self.limit += PAGE

    def open_page(self) -> None:
        self.hide_claim()
        self.clear_filters()
        self.load()

    def load(self) -> None:
        source = get_source()
        self.source_label = source.label
        try:
            users = source.list_users()
            circles = source.list_circles()
        except SourceError as exc:
            # Keep what was on screen: blanking the list would read as "there is
            # nobody", the one wrong thing to imply when the truth is "I could
            # not ask".
            self._say(f"Could not load the list — {exc}", error=True)
            return
        self.users = [
            UserRow(
                id=u.id,
                name=u.name,
                language=ui.language_name(u.preferred_language),
                language_code=u.preferred_language,
                role=u.role.value,
            )
            for u in users
        ]
        ticked = {c.id for c in self.circles if c.ticked}
        self.circles = [
            CircleChoice(id=c.id, name=c.name, kind=c.kind.value, ticked=c.id in ticked)
            for c in circles
        ]
        if all(c.id != self.filter_circle for c in self.circles):
            self.filter_circle = ANY
        self._read_circle()

    # -- the form -------------------------------------------------------------

    def set_form_name(self, value: str) -> None:
        self.form_name = value

    def set_form_language(self, code: str) -> None:
        self.form_language = code

    def set_form_role(self, role: str) -> None:
        self.form_role = role

    def toggle_circle(self, circle_id: str, ticked: bool) -> None:
        self.circles = [
            dataclasses.replace(c, ticked=ticked) if c.id == circle_id else c for c in self.circles
        ]

    def create_member(self) -> None:
        name = self.form_name.strip()
        if not name:
            self._say("Please type the person's name first.", error=True)
            return
        try:
            body = AdminUserCreate(
                name=name,
                preferred_language=self.form_language,
                role=self.form_role,
                circle_ids=[c.id for c in self.circles if c.ticked],
            )
            created = get_source().create_user(body)
        except SourceError as exc:
            # Nothing was created (the gateway refuses the whole request), and
            # the form is kept so the admin can simply try again.
            self._say(f"{name} was not added — {exc}", error=True)
            return
        # `created.access_token` is deliberately not kept: see this module's docstring.
        self.form_name = ""
        self.circles = [dataclasses.replace(c, ticked=False) for c in self.circles]
        self._say(f"{created.user.name} has been added. {SIGN_IN_NEXT}")
        self.load()

    # -- people already here ----------------------------------------------------

    def change_role(self, user_id: str, role: str) -> None:
        try:
            updated = get_source().set_user_role(user_id, SiteRole(role))
        except SourceError as exc:
            self._say(f"The role was not changed — {exc}", error=True)
            self.load()  # put the drop-down back to what is really stored
            return
        self._say(f"{updated.name} is now {updated.role.value}.")
        self.load()

    # -- signing someone in on their phone --------------------------------------------------------

    def show_claim(self, user_id: str):
        name = next((u.name for u in self.users if u.id == user_id), "")
        app = elder_app_url()
        if not app:
            self._say(
                "The sign-in QR needs the app's web address, and none is set. Ask whoever runs "
                f"this console to set {APP_URL_ENV} (for example https://app.example.org).",
                error=True,
            )
            return
        try:
            claim = get_source().issue_claim(user_id)
        except SourceError as exc:
            self._say(f"No sign-in QR was made — {exc}", error=True)
            return
        link = f"{app}/claim#claim={claim.claim_code}"
        self.claim_user_id = user_id
        self.claim_name = name
        self.claim_link = link
        self.claim_qr = ui.qr_data_uri(link)
        self.claim_until = claim.expires_at.strftime("%d %B %Y").lstrip("0")
        self.banner = ""
        return rx.scroll_to(CLAIM_BOX_ID)

    def hide_claim(self) -> None:
        self.claim_user_id = ""
        self.claim_name = ""
        self.claim_link = ""
        self.claim_qr = ""
        self.claim_until = ""


# --- the page --------------------------------------------------------------------------------
def _circle_tick(choice: CircleChoice) -> rx.Component:
    # The whole row is one <label>, so tapping the name ticks the box too: the box alone is
    # about 20 px, too small a target for the people this is for.
    return rx.text(
        rx.hstack(
            rx.checkbox(
                checked=choice.ticked,
                on_change=lambda ticked: MembersState.toggle_circle(choice.id, ticked),
                aria_label="Put them in " + choice.name,
                size="3",
                style={"width": "28px", "height": "28px"},
            ),
            rx.text(choice.name, as_="span", style={"font_size": "18px"}),
            ui.pill(choice.kind),
            align="center",
            spacing="3",
        ),
        as_="label",
        style={"display": "block", "min_height": "56px", "padding": "8px 0", "cursor": "pointer"},
    )


def _add_form() -> rx.Component:
    return ui.card(
        rx.heading("Add a person", size="5"),
        ui.label("Name"),
        ui.text_field(
            "Their name",
            MembersState.form_name,
            MembersState.set_form_name,
            aria_label="Name of the new person",
        ),
        ui.label("Language they read and listen in"),
        ui.language_picker(MembersState.form_language, MembersState.set_form_language),
        ui.label("Circles to put them in"),
        rx.cond(
            MembersState.circles.length() > 0,
            rx.vstack(rx.foreach(MembersState.circles, _circle_tick), align="start", spacing="1"),
            rx.text(
                "There are no circles yet — make one on the Circles page.",
                style={"color": COLOR["muted"]},
            ),
        ),
        ui.label("Role"),
        ui.select(
            ROLES, MembersState.form_role, MembersState.set_form_role, "Role for the new person"
        ),
        rx.text(
            "Elder takes part in circles. Moderator also reviews held messages. "
            "Admin also manages people.",
            style={"color": COLOR["muted"], "margin_top": "6px"},
        ),
        rx.box(ui.big_button("Add this person", MembersState.create_member), margin_top="20px"),
        rx.text(SIGN_IN_NEXT, style={"color": COLOR["muted"], "margin_top": "12px"}),
    )


def claim_box() -> rx.Component:
    """The QR for one person, at the top of the page while it is wanted."""
    return rx.cond(
        MembersState.claim_link != "",
        rx.box(
            ui.card(
                rx.flex(
                    rx.heading(
                        "Sign-in QR for " + MembersState.claim_name,
                        size="6",
                        style={"color": COLOR["green"]},
                    ),
                    rx.spacer(),
                    ui.big_button("Done", MembersState.hide_claim, primary=False),
                    align="center",
                    gap="12px",
                    wrap="wrap",
                ),
                rx.text(
                    "On "
                    + MembersState.claim_name
                    + "'s phone, open the camera and point it at this "
                    "code, then tap the link it shows. They are signed in to SatSandesh.",
                    style={"font_size": "18px", "margin_top": "8px"},
                ),
                rx.cond(
                    MembersState.claim_qr != "",
                    rx.image(
                        src=MembersState.claim_qr,
                        alt="Sign-in QR code for " + MembersState.claim_name,
                        style={
                            "width": "min(280px, 100%)",
                            "height": "auto",
                            "margin": "16px auto",
                            "display": "block",
                            "background": "white",
                        },
                    ),
                    rx.text(
                        "The QR picture could not be drawn here; use the link below instead.",
                        style={"color": COLOR["muted"], "margin": "12px 0"},
                    ),
                ),
                rx.text(
                    "It works once, until "
                    + MembersState.claim_until
                    + ". Making a new one cancels "
                    "this one. Press Done when they are signed in.",
                    style={"font_weight": "700"},
                ),
                ui.label("Or send them the link"),
                rx.flex(
                    rx.input(
                        value=MembersState.claim_link,
                        read_only=True,
                        aria_label="Sign-in link for " + MembersState.claim_name,
                        style={
                            **ui.FIELD_STYLE,
                            "flex": "1",
                            "min_width": "220px",
                            "font_size": "15px",
                        },
                    ),
                    ui.big_button(
                        "Copy link",
                        rx.set_clipboard(MembersState.claim_link),
                        primary=False,
                        aria_label="Copy the sign-in link for " + MembersState.claim_name,
                    ),
                    gap="12px",
                    wrap="wrap",
                    align="center",
                ),
                rx.text(
                    "Anyone who opens this link first is signed in as "
                    + MembersState.claim_name
                    + ". Send it only to them, and only in a private message.",
                    style={"color": COLOR["muted"], "font_size": "15px", "margin_top": "8px"},
                ),
                style={"border": f"2px solid {COLOR['green']}"},
            ),
            id=CLAIM_BOX_ID,
            style={"scroll_margin_top": "12px"},
        ),
        rx.fragment(),
    )


def _person_row(row: UserRow) -> rx.Component:
    return rx.flex(
        rx.box(
            rx.link(
                row.name,
                href=MEMBERS_ROUTE + "/" + row.id,
                style={
                    "font_weight": "700",
                    "color": COLOR["green"],
                    "display": "inline-block",
                    "padding": "8px 0",
                },
            ),
            rx.text(
                row.language,
                # So a screen reader reads తెలుగు in Telugu, not as English.
                custom_attrs={"lang": row.language_code},
                style={"color": COLOR["muted"], "font_size": "16px"},
            ),
            style={"flex": "1", "min_width": "180px"},
        ),
        ui.select(
            ROLES,
            row.role,
            lambda role: MembersState.change_role(row.id, role),
            "Role of " + row.name,
        ),
        ui.big_button(
            "Sign-in QR",
            MembersState.show_claim(row.id),
            primary=False,
            aria_label="Sign-in QR for " + row.name,
        ),
        gap="12px",
        align="center",
        wrap="wrap",
        style={"padding": "12px 0", "border_bottom": f"1px solid {COLOR['line']}"},
    )


def _filter(label: str, value: rx.Var, on_change, any_label: str, *items) -> rx.Component:
    """A drop-down whose first choice narrows nothing. The name goes on the trigger (ui.select)."""
    return rx.select.root(
        rx.select.trigger(aria_label=label, style=ui.SELECT_TRIGGER_STYLE),
        rx.select.content(rx.select.item(any_label, value=ANY), *items),
        value=value,
        on_change=on_change,
        size="3",
    )


def _option(option: rx.Var) -> rx.Component:
    return rx.select.item(option.label, value=option.value)


def _finder() -> rx.Component:
    return rx.box(
        rx.input(
            value=MembersState.query,
            on_change=MembersState.set_query,
            placeholder="Search by name",
            aria_label="Search by name",
            style=ui.FIELD_STYLE,
        ),
        rx.flex(
            _filter(
                "Filter by role",
                MembersState.filter_role,
                MembersState.set_filter_role,
                "Any role",
                *[rx.select.item(role, value=role) for role in ROLES],
            ),
            _filter(
                "Filter by language",
                MembersState.filter_language,
                MembersState.set_filter_language,
                "Any language",
                rx.foreach(MembersState.language_options, _option),
            ),
            _filter(
                "Filter by circle",
                MembersState.filter_circle,
                MembersState.set_filter_circle,
                "Any circle",
                rx.foreach(MembersState.circles, lambda c: rx.select.item(c.name, value=c.id)),
            ),
            wrap="wrap",
            style={"gap": "10px", "margin_top": "10px"},
        ),
        rx.flex(
            rx.text(MembersState.found),
            rx.cond(
                MembersState.filtering,
                ui.big_button("Show everyone", MembersState.clear_filters, primary=False),
            ),
            align="center",
            wrap="wrap",
            style={"gap": "16px", "margin_top": "10px"},
        ),
    )


def members_page() -> rx.Component:
    return ui.page(
        MEMBERS_ROUTE,
        ui.heading("Members", "Everyone in the community. Add a new person here."),
        ui.banner(MembersState.banner, MembersState.banner_is_error, MembersState.announced),
        claim_box(),
        rx.link(
            "Add many people from a spreadsheet",
            href="/members/import",
            style={"color": COLOR["green"], "display": "inline-block", "padding": "8px 0 16px"},
        ),
        ui.columns(
            _add_form(),
            ui.card(
                rx.heading("Everyone", size="5"),
                rx.cond(
                    MembersState.users.length() > 0,
                    rx.box(
                        _finder(),
                        rx.foreach(MembersState.shown, _person_row),
                        rx.cond(
                            MembersState.shown.length() == 0,
                            rx.text("No one matches.", style={"padding": "12px 0"}),
                        ),
                        rx.cond(
                            MembersState.hidden > 0,
                            rx.box(
                                rx.text(MembersState.hidden, " more not shown."),
                                ui.big_button("Show more", MembersState.show_more, primary=False),
                                style={"padding": "12px 0"},
                            ),
                        ),
                    ),
                    rx.text("No one yet.", style={"color": COLOR["muted"]}),
                ),
            ),
        ),
        rx.text(MembersState.source_label, style={"color": COLOR["muted"], "font_size": "14px"}),
        on_mount=MembersState.open_page,
        two_up=True,
    )

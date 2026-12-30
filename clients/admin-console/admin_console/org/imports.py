"""Adding many members from a CSV file. Route `/members/import`.

Checked first, then confirmed by typing how many, and every line ends with what happened to
it. The gateway adds one person at a time and cannot delete one, so the page says there is
no undo before anyone is added.

The chosen file is read in the browser and its text sent over the page's own connection,
which the sign-in guard watches. Reflex's upload component would open a second way into the
server, so it is not used.
"""

from __future__ import annotations

import dataclasses

import reflex as rx

from admin_console.org import import_rules as rules
from admin_console.org import ui
from admin_console.org.context import get_source
from admin_console.org.members import MEMBERS_ROUTE
from admin_console.org.ui import COLOR
from admin_console.source import SourceError
from contracts.chat.admin_org import AdminUserCreate

IMPORT_ROUTE = "/members/import"
EXAMPLE = rules.EXAMPLE
MAX_BYTES, MAX_ROWS = rules.MAX_BYTES, rules.MAX_ROWS
GIVE_UP_AFTER = 3  # failures in a row: the server is not answering
FILE_ID = "members-csv"
READ_FILE = f"""(async () => {{
  const input = document.getElementById("{FILE_ID}");
  const file = input && input.files && input.files[0];
  if (!file) return {{}};
  if (file.size > {rules.MAX_BYTES}) {{ input.value = ""; return {{error: "big"}}; }}
  try {{
    const text = await file.text();
    input.value = "";
    return {{text}};
  }} catch (error) {{
    return {{error: "read"}};
  }}
}})()"""


@dataclasses.dataclass
class ImportRow:
    line: int
    name: str
    status: str
    detail: str
    why: str


def _people(count: int) -> str:
    return f"{count} {'person' if count == 1 else 'people'}"


def _row(person: rules.Person) -> ImportRow:
    return ImportRow(person.line, person.name, person.status, person.detail, person.why)


class ImportState(rx.State):
    text: str = ""
    include_known: bool = False
    rows: list[ImportRow] = []
    ready: int = 0
    typed: str = ""
    problem: str = ""
    done: str = ""

    def open_page(self) -> None:
        self._clear_check()
        self.text, self.include_known = "", False
        try:
            get_source().list_users()  # someone the server turns away is told at once
        except SourceError as exc:
            self.problem = f"Could not open this page — {exc}"

    def _clear_check(self) -> None:
        self.rows, self.ready, self.typed, self.problem, self.done = [], 0, "", "", ""

    def set_text(self, value: str) -> None:
        self._clear_check()  # a check of other text would mislead
        self.text = value

    def set_include_known(self, value: bool) -> None:
        self.include_known = value
        if self.rows and not self.done:
            self.check()

    def set_typed(self, value: str) -> None:
        self.typed = value

    def load_file(self, result: dict) -> None:
        error = (result or {}).get("error")
        if error:
            self._clear_check()
            self.text = ""
            self.problem = rules.TOO_BIG if error == "big" else "That file could not be read."
        elif "text" in (result or {}):
            self.text = str(result["text"])
            self.check()

    def _plan(self) -> list[rules.Person] | None:
        """What would happen now, against the members and circles as they are now."""
        try:
            rows = rules.read(self.text)
            source = get_source()
            names = [u.name for u in source.list_users()]
            circles = [(c.id, c.name) for c in source.list_circles()]
        except ValueError as error:
            self.problem = str(error)
            return None
        except SourceError as exc:
            self.problem = f"Could not check the list — {exc}"
            return None
        return rules.plan(rows, names, circles, self.include_known)

    def check(self) -> None:
        self._clear_check()
        people = self._plan()
        if people is not None:
            self.rows = [_row(p) for p in people]
            self.ready = sum(p.status == rules.READY for p in people)

    def confirm(self) -> None:
        if not self.ready:
            return  # nothing checked, or already added
        if self.typed.strip() != str(self.ready):
            self.problem = f"Type {self.ready} in the box to add them."
            return
        shown = self.rows
        self.problem = ""
        people = self._plan()
        if people is None:
            return
        if [_row(p) for p in people] != shown:
            self.check()
            self.problem = "The members or circles changed since the check. Look again."
            return
        self._add(people)

    def _add(self, people: list[rules.Person]) -> None:
        added, failed_in_a_row, results = 0, 0, []
        for person in people:
            row = _row(person)
            results.append(row)
            if person.status != rules.READY:
                continue
            if failed_in_a_row >= GIVE_UP_AFTER:
                row.status, row.why = "Not tried", "The server stopped answering."
                continue
            try:
                body = AdminUserCreate(
                    name=person.name,
                    preferred_language=person.language,
                    role=person.role,
                    circle_ids=person.circle_ids,
                )
                # The sign-in token in the answer is dropped unseen, as on the Members page.
                get_source().create_user(body)
            except (SourceError, ValueError) as exc:
                row.status, row.why = "Failed", str(exc)
                failed_in_a_row += 1
                continue
            row.status, added, failed_in_a_row = "Added", added + 1, 0
        missed = len(people) - added
        self.rows, self.ready, self.typed, self.text = results, 0, "", ""
        self.done = f"{_people(added)} added."
        if missed:
            self.done += f" {missed} not added: see each line. Checking the same file again "
            self.done += "leaves out whoever is already a member."


# -- drawing --


def _result(row: rx.Var) -> rx.Component:
    return rx.box(
        rx.text(row.status, ": ", row.name, weight="bold"),
        rx.text("Person ", row.line, " — ", row.detail, style={"color": COLOR["muted"]}),
        rx.cond(row.why != "", rx.text(row.why)),
        style={
            "padding": "8px 0",
            "border_bottom": f"1px solid {COLOR['line']}",
            "overflow_wrap": "anywhere",
        },
    )


def _choose() -> rx.Component:
    return ui.card(
        rx.heading("1. Choose the list", size="5", as_="h2"),
        rx.text(
            "The first line names the columns: name, language, role, circles. Only name is "
            "needed. Language: Telugu, Hindi or English (Telugu if empty). Role: elder or "
            "moderator. Put a ; between two circles."
        ),
        ui.big_button(
            "Download an example",
            rx.download(data=EXAMPLE, filename="members-example.csv"),
            primary=False,
        ),
        rx.el.label(
            ui.label("Choose a CSV file"),
            rx.el.input(
                id=FILE_ID,
                type="file",
                accept=".csv,.tsv,.txt,text/csv",
                on_change=rx.call_script(READ_FILE, callback=ImportState.load_file),
                style={
                    "max_width": "100%",
                    "font_size": "18px",
                    # Without this the button is drawn as plain words.
                    "&::file-selector-button": {
                        "min_height": "48px",
                        "padding": "0 16px",
                        "margin_right": "12px",
                        "font_size": "18px",
                        "font_weight": "700",
                        "color": COLOR["green"],
                        "background": COLOR["card"],
                        "border": f"2px solid {COLOR['green']}",
                        "border_radius": "12px",
                        "cursor": "pointer",
                    },
                },
            ),
            style={"display": "block", "margin_top": "8px"},
        ),
        ui.label("Or paste the rows from a spreadsheet here"),
        rx.text_area(
            value=ImportState.text,
            on_change=ImportState.set_text,
            aria_label="Rows to add",
            style={"width": "100%", "min_height": "140px", "font_size": "16px"},
        ),
        rx.box(ui.big_button("Check the list", ImportState.check), margin_top="12px"),
    )


def _confirm() -> rx.Component:
    return rx.cond(
        ImportState.ready > 0,
        ui.card(
            rx.heading("2. Add them", size="5", as_="h2"),
            rx.text(
                "People to add: ",
                ImportState.ready,
                ". A person cannot be removed once added, so look over the lines first.",
                weight="bold",
            ),
            ui.label("To confirm, type the number of people to add"),
            ui.text_field(
                "Number of people",
                ImportState.typed,
                ImportState.set_typed,
                aria_label="Number of people to add, to confirm",
                input_mode="numeric",
            ),
            rx.box(ui.big_button("Add them", ImportState.confirm), margin_top="12px"),
            # The banner that announces this is at the top, out of sight from here.
            rx.text(ImportState.problem, weight="bold"),
        ),
    )


def import_page() -> rx.Component:
    return ui.page(
        MEMBERS_ROUTE,
        ui.heading("Add many people", "From a list in a spreadsheet."),
        rx.link("Back to Members", href=MEMBERS_ROUTE, style={"color": COLOR["green"]}),
        ui.banner(
            rx.cond(ImportState.problem != "", ImportState.problem, ImportState.done),
            ImportState.problem != "",
        ),
        _choose(),
        rx.flex(
            rx.checkbox(
                checked=ImportState.include_known,
                on_change=ImportState.set_include_known,
                size="3",
                aria_label="Also add people whose name is already on the list",
            ),
            rx.text("Also add people whose name is already on the list"),
            align="center",
            style={"gap": "10px", "min_height": "48px"},
        ),
        _confirm(),
        rx.foreach(ImportState.rows, _result),
        on_mount=ImportState.open_page,
    )

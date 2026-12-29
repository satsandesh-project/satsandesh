"""Changing many people at once. Route `/circles/bulk`: add, take out, or move (moving
everyone merges one circle into another).

Always three steps: choose, look at what will happen, then do it. Taking out and moving want
a typed word (admin_console/confirm.py). The last change can be undone while the page is open.
"""

from __future__ import annotations

import dataclasses

import reflex as rx

from admin_console import confirm
from admin_console.org import bulk_rules as rules
from admin_console.org import ui
from admin_console.org.circles import CIRCLES_ROUTE
from admin_console.org.context import get_source
from admin_console.org.ui import COLOR
from admin_console.source import SourceError

MAX_AT_ONCE = 200
WORDS = {"remove": "remove", "move": "move"}  # adding harms nobody: no typed word
MODES = [("add", "Add people"), ("remove", "Take people out"), ("move", "Move or merge")]


@dataclasses.dataclass
class Choice:
    id: str
    name: str
    announcement: bool


class BulkState(rx.State):
    circles: list[Choice] = []
    mode: str = "add"
    circle_id: str = ""
    target_id: str = ""
    people: list[rules.Person] = []
    query: str = ""
    preview: list[str] = []
    typed: str = ""
    problem: str = ""
    done: str = ""
    results: list[str] = []
    undo_label: str = ""
    # Kept by the server only.
    _seen: list = []  # what the preview was made from
    _records: list[rules.Record] = []
    _undo: list[str] = []  # mode, circle, target of the change that can be undone

    @rx.var
    def shown(self) -> list[rules.Person]:
        needle = self.query.strip().casefold()
        return [p for p in self.people if needle in p.name.casefold()]

    @rx.var
    def ticked(self) -> int:
        return sum(p.ticked for p in self.people)

    def open_page(self) -> None:
        self.circle_id, self.target_id, self.mode, self.query = "", "", "add", ""
        self.people, self.results, self.done, self.problem = [], [], "", ""
        self._forget_undo()
        self._drop_preview()
        try:
            found = get_source().list_circles()
        except SourceError as exc:
            self.circles = []
            self.problem = f"Could not open this page — {exc}"
            return
        self.circles = [Choice(c.id, c.name, c.kind.value == "announcement") for c in found]

    def _drop_preview(self) -> None:
        self.preview, self.typed, self._seen = [], "", []

    def _forget_undo(self) -> None:
        self.undo_label, self._records, self._undo = "", [], []

    def _listed(self, circle_id: str) -> str:
        """The id if it is a circle on the list, else "". It comes from the browser."""
        return circle_id if any(c.id == circle_id for c in self.circles) else ""

    def _circle(self, circle_id: str) -> Choice:
        return next(c for c in self.circles if c.id == circle_id)

    def set_mode(self, mode: str) -> None:
        if mode in dict(MODES):
            self.mode, self.target_id, self.problem = mode, "", ""
            self._load_people(keep=False)

    def set_circle(self, circle_id: str) -> None:
        self.circle_id, self.problem, self.query = self._listed(circle_id), "", ""
        if self.target_id == self.circle_id:
            self.target_id = ""
        self._load_people(keep=False)

    def set_target(self, circle_id: str) -> None:
        circle_id = self._listed(circle_id)
        self.target_id = "" if circle_id == self.circle_id else circle_id
        self.problem = ""
        self._drop_preview()

    def _read(self) -> list[rules.Person]:
        """Who can be ticked, as the server has it now. Raises SourceError."""
        source = get_source()
        members = source.list_members(self.circle_id)
        if self.mode != "add":
            return [rules.Person(m.user_id, m.name, m.role.value) for m in members]
        inside = {m.user_id for m in members}
        return [
            rules.Person(u.id, u.name, rules.MEMBER)
            for u in source.list_users()
            if u.id not in inside
        ]

    def _load_people(self, *, keep: bool) -> None:
        ticked = {p.id for p in self.people if p.ticked} if keep else set()
        self.people = []
        self._drop_preview()
        if not self.circle_id:
            return
        try:
            found = self._read()
        except SourceError as exc:
            self.problem = f"Could not see who is in that circle — {exc}"
            return
        self.people = [dataclasses.replace(p, ticked=p.id in ticked) for p in found]

    def set_query(self, value: str) -> None:
        self.query = value
        self._drop_preview()

    def toggle(self, person_id: str, ticked: bool) -> None:
        self.people = [
            dataclasses.replace(p, ticked=ticked) if p.id == person_id else p for p in self.people
        ]
        self._drop_preview()

    def tick_all(self) -> None:
        """Only those on screen: ticking people nobody can see is how mistakes happen."""
        visible = {p.id for p in self.shown}
        self.people = [
            dataclasses.replace(p, ticked=True) if p.id in visible else p for p in self.people
        ]
        self._drop_preview()

    def untick_all(self) -> None:
        self.people = [dataclasses.replace(p, ticked=False) for p in self.people]
        self._drop_preview()

    def set_typed(self, value: str) -> None:
        self.typed, self.problem = value, ""

    def _already(self) -> set[str]:
        """Who is in the target now. Raises SourceError."""
        if self.mode != "move":
            return set()
        return {m.user_id for m in get_source().list_members(self.target_id)}

    def review(self) -> None:
        self.problem, self.done, self.results = "", "", []
        self._drop_preview()
        chosen = [p for p in self.people if p.ticked]
        if not self.circle_id:
            self.problem = "Choose a circle first."
        elif not chosen:
            self.problem = "Tick at least one person."
        elif len(chosen) > MAX_AT_ONCE:
            self.problem = f"Change {MAX_AT_ONCE} people at a time at most."
        elif self.mode == "move" and not self.target_id:
            self.problem = "Choose the circle to move them to."
        if self.problem:
            return
        try:
            already = self._already()
        except SourceError as exc:
            self.problem = f"Could not check — {exc}"
            return
        target = self._circle(self.target_id) if self.mode == "move" else None
        self.preview = rules.preview(
            self.mode,
            chosen,
            len(self.people),
            self._circle(self.circle_id).name,
            target.name if target else "",
            bool(target and target.announcement),
            already,
        )
        self._seen = self._picture(self.people, already)

    def _picture(self, people: list[rules.Person], already: set[str]) -> list:
        return [sorted((p.id, p.role) for p in people), sorted(already)]

    def apply(self):
        if not self.preview:
            return
        word = WORDS.get(self.mode)
        if word and not confirm.matches(self.typed, word):
            self.problem = confirm.hint(word)
            return
        try:
            people, already = self._read(), self._already()
        except SourceError as exc:
            self.problem = f"Could not check, so nothing was changed — {exc}"
            return
        if self._picture(people, already) != self._seen:
            self._load_people(keep=True)
            self.review()
            self.problem = "The circle changed since you looked. Check the list again."
            return
        chosen = [p for p in self.people if p.ticked]
        source, mode = get_source(), self.mode
        circle, target = self.circle_id, self.target_id
        outcome = rules.one_by_one(
            chosen, lambda p: rules.change(source, mode, p, circle, target, already)
        )
        worked = sum(ok for _, _, ok, _ in outcome)
        self.results = [f"{person.name}: {text}" for person, text, _, _ in outcome]
        self.done = f"{worked} of {rules.people_word(len(chosen))} changed."
        if worked < len(chosen):
            self.done += " See each line below."
        self._records = [record for _, _, _, record in outcome if record]
        self._undo = [mode, circle, target]
        self.undo_label = "Undo this change" if self._records else ""
        self._load_people(keep=False)
        return rx.call_script("window.scrollTo(0, 0)")  # the result and undo are at the top

    def undo(self):
        if not self._records:
            return
        mode, circle, target = self._undo
        source = get_source()
        outcome = rules.one_by_one(
            list(self._records), lambda r: rules.put_back(source, mode, r, circle, target)
        )
        left = [record for record, _, ok, _ in outcome if not ok]
        self.results = [f"{record.name}: {text}" for record, text, _, _ in outcome]
        self.done = "Undone." if not left else "Not all of it was undone. Press Undo to try again."
        self._records = left
        self.undo_label = "Undo this change" if left else ""
        self._load_people(keep=False)


# -- drawing --


def _pick(label: str, value: rx.Var, on_change) -> rx.Component:
    return rx.box(
        ui.label(label),
        rx.select.root(
            rx.select.trigger(
                placeholder="Choose a circle", aria_label=label, style=ui.SELECT_TRIGGER_STYLE
            ),
            rx.select.content(
                rx.foreach(BulkState.circles, lambda c: rx.select.item(c.name, value=c.id))
            ),
            value=value,
            on_change=on_change,
            size="3",
        ),
    )


def _mode_button(mode: str, words: str) -> rx.Component:
    return ui.big_button(
        words,
        BulkState.set_mode(mode),
        primary=False,
        custom_attrs=ui.toggle_attrs(BulkState.mode == mode),
        # A border three times as thick marks the choice; colour alone would not.
        border_width=rx.cond(BulkState.mode == mode, "6px", "2px"),
    )


def _person(person: rx.Var) -> rx.Component:
    return rx.el.label(
        rx.checkbox(
            checked=person.ticked,
            on_change=lambda on: BulkState.toggle(person.id, on),
            size="3",
        ),
        rx.el.span(person.name),
        rx.cond(
            (BulkState.mode != "add") & (person.role != rules.MEMBER),
            rx.el.span(" (", person.role, ")", style={"color": COLOR["muted"]}),
        ),
        style={
            "display": "flex",
            "align_items": "center",
            "gap": "12px",
            "min_height": "48px",
            "overflow_wrap": "anywhere",
            "cursor": "pointer",
        },
    )


def _choose() -> rx.Component:
    return ui.card(
        rx.heading("1. Choose", size="5", as_="h2"),
        rx.flex(
            *[_mode_button(mode, words) for mode, words in MODES],
            wrap="wrap",
            style={"gap": "10px"},
        ),
        _pick("Circle", BulkState.circle_id, BulkState.set_circle),
        rx.cond(
            BulkState.mode == "move",
            _pick("Move them to", BulkState.target_id, BulkState.set_target),
        ),
        rx.cond(
            BulkState.circle_id != "",
            rx.box(
                ui.label("Who"),
                ui.text_field(
                    "Search by name",
                    BulkState.query,
                    BulkState.set_query,
                    aria_label="Search by name",
                ),
                rx.flex(
                    ui.big_button("Tick all shown", BulkState.tick_all, primary=False),
                    ui.big_button("Untick all", BulkState.untick_all, primary=False),
                    wrap="wrap",
                    style={"gap": "10px", "margin": "10px 0"},
                ),
                rx.text(BulkState.ticked, " ticked."),
                rx.foreach(BulkState.shown, _person),
                rx.cond(BulkState.shown.length() == 0, rx.text("No one to show.")),
                rx.box(ui.big_button("Show what will happen", BulkState.review), margin_top="12px"),
            ),
        ),
    )


def _check() -> rx.Component:
    lines = rx.foreach(BulkState.preview, lambda line: rx.text(line, style={"margin_top": "6px"}))
    word_panel = [
        rx.cond(
            BulkState.mode == mode,
            confirm.panel(
                lines=BulkState.preview,
                word=word,
                value=BulkState.typed,
                on_type=BulkState.set_typed,
                problem=BulkState.problem,
                confirm_label="Do it",
                on_confirm=BulkState.apply,
                on_cancel=BulkState.untick_all,
                subject="this change",
            ),
        )
        for mode, word in WORDS.items()
    ]
    return rx.cond(
        BulkState.preview.length() > 0,
        ui.card(
            rx.heading("2. Check, then do it", size="5", as_="h2"),
            *word_panel,
            rx.cond(
                BulkState.mode == "add",
                rx.box(
                    lines,
                    rx.box(ui.big_button("Add them", BulkState.apply), margin_top="12px"),
                ),
            ),
            overflow_wrap="anywhere",
        ),
    )


def bulk_page() -> rx.Component:
    return ui.page(
        CIRCLES_ROUTE,
        ui.heading("Change many at once", "Add, take out, or move people between circles."),
        rx.link("Back to Circles", href=CIRCLES_ROUTE, style={"color": COLOR["green"]}),
        ui.banner(
            rx.cond(BulkState.problem != "", BulkState.problem, BulkState.done),
            BulkState.problem != "",
        ),
        rx.cond(
            BulkState.undo_label != "",
            rx.box(
                ui.big_button(BulkState.undo_label, BulkState.undo, primary=False),
                margin_bottom="16px",
            ),
        ),
        rx.foreach(BulkState.results, lambda line: rx.text(line)),
        _choose(),
        _check(),
        on_mount=BulkState.open_page,
    )

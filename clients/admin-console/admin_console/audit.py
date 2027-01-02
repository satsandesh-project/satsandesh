"""The Audit log page. Route `/audit`: who did what, filtered, and saved as CSV.

Read only: the gateway's `admin_actions` log is append-only and this page has nothing that
writes. `GET /admin/actions` has no filters, so the whole log is read and filtered here.
The gateway refuses it to anyone who is not a site admin.

It covers members, circles, announcements and satsang sessions. Moderation decisions are kept
with each message, and thoughts, examples and bhajan actions are not recorded by the gateway;
the page says so rather than looking complete. No reason is recorded for any action yet.
"""

from __future__ import annotations

import csv
import dataclasses
import io
import json
from datetime import UTC, date, datetime, timedelta, timezone

import reflex as rx

from admin_console.org import ui
from admin_console.org.context import get_source
from admin_console.org.source import FixtureOrgSource
from admin_console.source import SourceError
from contracts.chat.admin_org import AdminActionKind, AdminActionOut

AUDIT_ROUTE = "/audit"
ZONE = timezone(timedelta(hours=5, minutes=30))  # India, as on the Print page
PAGE_SIZE = 100
ANYONE = "Anyone"
ANY_ACTION = "Any action"

ACTION_WORDS = {
    AdminActionKind.USER_CREATE: "Added a person",
    AdminActionKind.USER_SET_ROLE: "Changed a person's role",
    AdminActionKind.USER_REISSUE_TOKEN: "Made a new sign-in token",
    AdminActionKind.USER_ISSUE_CLAIM: "Made a sign-in code",
    AdminActionKind.CIRCLE_CREATE: "Made a circle",
    AdminActionKind.CIRCLE_RENAME: "Renamed a circle",
    AdminActionKind.MEMBER_ADD: "Added someone to a circle",
    AdminActionKind.MEMBER_SET_ROLE: "Changed someone's role in a circle",
    AdminActionKind.MEMBER_REMOVE: "Removed someone from a circle",
    AdminActionKind.ANNOUNCEMENT_PUBLISH: "Sent an announcement",
    AdminActionKind.ADMIN_PROMOTE: "Made an administrator",
    AdminActionKind.SESSION_CREATE: "Scheduled a satsang",
    AdminActionKind.SESSION_CANCEL: "Cancelled a satsang",
    AdminActionKind.SESSION_ROTATE_KEY: "Changed a satsang's stream key",
    AdminActionKind.SESSION_END: "Ended a satsang",
    AdminActionKind.ERASURE_APPROVE: "Erased a person's data",
    AdminActionKind.ERASURE_DECLINE: "Declined a request to be erased",
}


def action_words(kind: AdminActionKind) -> str:
    # A kind added to the contract later shows its own name rather than breaking the page.
    return ACTION_WORDS.get(kind, kind.value)


@dataclasses.dataclass
class AuditRow:
    when: str
    day: str  # YYYY-MM-DD in India, for the date filters
    utc: str
    who: str
    who_id: str
    what: str
    action: str
    target_type: str
    target: str
    target_id: str
    change: str
    details: str


def _short(kind: str, value: str) -> str:
    return f"{kind} ({value[-8:]})"


def _change(entry: AdminActionOut) -> str:
    d = entry.details
    if "from_role" in d and "to_role" in d:
        return f"{d['from_role']} → {d['to_role']}"
    if "from_name" in d and "to_name" in d:
        return f"{d['from_name']} → {d['to_name']}"
    if entry.action is AdminActionKind.ANNOUNCEMENT_PUBLISH and "length" in d:
        return f"{d['length']} characters"
    if "role" in d:
        return f"role: {d['role']}"
    return ""


def to_row(entry: AdminActionOut, people: dict[str, str], circles: dict[str, str]) -> AuditRow:
    def person(user_id: str) -> str:
        return people.get(user_id) or _short("Unknown person", user_id)

    target_id = entry.target_id or ""
    if entry.target_type == "all_circles":
        target = "Every announcement circle"
    elif entry.target_type == "user":
        target = people.get(target_id) or entry.details.get("name") or person(target_id)
    elif entry.target_type == "circle":
        target = circles.get(target_id) or _short("Unknown circle", target_id)
        # For a member.* entry the circle is the target; say which person too.
        if member := entry.details.get("user_id"):
            target = f"{person(str(member))} — {target}"
    else:
        target = _short("Satsang", target_id)

    created = entry.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    local = created.astimezone(ZONE)
    return AuditRow(
        when=f"{local.day} {local:%b %Y, %H:%M}",
        day=local.date().isoformat(),
        utc=created.astimezone(UTC).isoformat(),
        who=person(entry.admin_id),
        who_id=entry.admin_id,
        what=action_words(entry.action),
        action=entry.action.value,
        target_type=entry.target_type,
        target=str(target),
        target_id=target_id,
        change=_change(entry),
        details=json.dumps(entry.details, ensure_ascii=False, sort_keys=True),
    )


CSV_COLUMNS = {
    "Time (India)": "when",
    "Time (UTC)": "utc",
    "Done by": "who",
    "Done by (ID)": "who_id",
    "What": "what",
    "Action code": "action",
    "Target type": "target_type",
    "Target": "target",
    "Target ID": "target_id",
    "Change": "change",
    "Details": "details",
}


def _cell(value: str) -> str:
    # A spreadsheet runs a cell that starts like a formula, and names are typed by people.
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def rows_to_csv(rows: list[AuditRow]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        writer.writerow([_cell(getattr(row, field)) for field in CSV_COLUMNS.values()])
    return "\ufeff" + out.getvalue()  # the mark makes Excel read it as UTF-8


def _date(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ""


class AuditState(rx.State):
    # Backend only: the browser is sent the rows on screen, not the whole log.
    _all: list[AuditRow] = []
    shown: list[AuditRow] = []
    shown_total: int = 0
    limit: int = PAGE_SIZE
    people: list[str] = [ANYONE]
    actor: str = ANYONE
    action: str = ANY_ACTION
    target: str = ""
    date_from: str = ""
    date_to: str = ""
    date_problem: str = ""
    empty_message: str = "Loading…"
    notice: str = ""
    loaded_at: str = ""
    banner: str = ""
    banner_is_error: bool = False
    source_label: str = ""

    def load(self) -> None:
        source = get_source()
        self.source_label = source.label
        try:
            entries, complete = source.list_all_actions()
            people = {u.id: u.name for u in source.list_users()}
            circles = {c.id: c.name for c in source.list_circles()}
        except SourceError as exc:
            self.banner_is_error = True
            if self.loaded_at:
                self.banner = (
                    f"Could not refresh the log — {exc} Showing what was loaded at "
                    f"{self.loaded_at}."
                )
            else:
                self.banner = f"Could not load the log — {exc}"
                self.empty_message = "The log could not be loaded."
            return
        if isinstance(source, FixtureOrgSource):
            # The sample data's acting admin is not one of its people.
            people[source._ADMIN] = "Sample administrator"
        self._all = [to_row(e, people, circles) for e in entries]
        self.people = [ANYONE, *sorted({r.who for r in self._all})]
        self.notice = (
            ""
            if complete
            else f"Older entries are not shown: this page reads the newest {len(entries)}."
        )
        self.loaded_at = datetime.now(ZONE).strftime("%H:%M")
        self.banner = ""
        self.banner_is_error = False
        self._apply()

    def _matching(self) -> list[AuditRow]:
        start, end = _date(self.date_from), _date(self.date_to)
        wanted = self.target.strip().casefold()
        return [
            r
            for r in self._all
            if (self.actor == ANYONE or r.who == self.actor)
            and (self.action == ANY_ACTION or r.what == self.action)
            and wanted in r.target.casefold()
            and (not start or r.day >= start)
            and (not end or r.day <= end)
        ]

    def _apply(self) -> None:
        rows = self._matching()
        self.shown = rows[: self.limit]
        self.shown_total = len(rows)
        start, end = _date(self.date_from), _date(self.date_to)
        self.date_problem = (
            "“From date” is after “To date”, so nothing can match."
            if start and end and start > end
            else ""
        )
        self.empty_message = (
            "No entry matches these filters." if self._all else "Nothing has been recorded yet."
        )

    def _filter(self, name: str, value: str) -> None:
        setattr(self, name, value)
        self.limit = PAGE_SIZE
        self._apply()

    def set_actor(self, value: str) -> None:
        self._filter("actor", value)

    def set_action(self, value: str) -> None:
        self._filter("action", value)

    def set_target(self, value: str) -> None:
        self._filter("target", value)

    def set_date_from(self, value: str) -> None:
        self._filter("date_from", value)

    def set_date_to(self, value: str) -> None:
        self._filter("date_to", value)

    def clear_filters(self) -> None:
        self.actor, self.action = ANYONE, ANY_ACTION
        self.target = self.date_from = self.date_to = ""
        self.limit = PAGE_SIZE
        self._apply()

    def show_more(self) -> None:
        self.limit += PAGE_SIZE
        self._apply()

    def csv_text(self) -> str:
        """Every entry that matches the filters, not only those on screen."""
        return rows_to_csv(self._matching())

    def download_csv(self):
        today = datetime.now(ZONE).date().isoformat()
        return rx.download(data=self.csv_text(), filename=f"satsandesh-audit-{today}.csv")


# --- the page --------------------------------------------------------------------------------
def _field(label: str, control: rx.Component) -> rx.Component:
    return rx.box(ui.label(label), control, style={"flex": "1 1 220px", "min_width": "0"})


def _date_field(label: str, value, on_change) -> rx.Component:
    return _field(
        label,
        ui.text_field(label, value, on_change, type="date"),
    )


def _filters() -> rx.Component:
    return ui.card(
        rx.heading("Narrow the list", size="5"),
        rx.flex(
            _field(
                "Done by",
                rx.select.root(
                    rx.select.trigger(aria_label="Done by", style=ui.SELECT_TRIGGER_STYLE),
                    rx.select.content(
                        rx.foreach(AuditState.people, lambda p: rx.select.item(p, value=p))
                    ),
                    value=AuditState.actor,
                    on_change=AuditState.set_actor,
                    size="3",
                ),
            ),
            _field(
                "Action",
                ui.select(
                    [ANY_ACTION, *ACTION_WORDS.values()],
                    AuditState.action,
                    AuditState.set_action,
                    "Action",
                ),
            ),
            _field(
                "Name of person or circle",
                ui.text_field("Name of person or circle", AuditState.target, AuditState.set_target),
            ),
            _date_field("From date", AuditState.date_from, AuditState.set_date_from),
            _date_field("To date", AuditState.date_to, AuditState.set_date_to),
            gap="12px",
            wrap="wrap",
        ),
        rx.cond(
            AuditState.date_problem != "",
            rx.text(AuditState.date_problem, style={"margin_top": "10px"}),
            rx.fragment(),
        ),
        rx.flex(
            ui.big_button("Show everything", AuditState.clear_filters, primary=False),
            ui.big_button("Refresh", AuditState.load, primary=False),
            ui.big_button("Save as CSV", AuditState.download_csv),
            gap="12px",
            wrap="wrap",
            style={"margin_top": "16px"},
        ),
    )


def _entry(row) -> rx.Component:
    return rx.box(
        rx.text(row.what, style={"font_weight": "700"}),
        rx.text(row.target),
        rx.cond(row.change != "", rx.text(row.change), rx.fragment()),
        rx.text(f"{row.when} · by {row.who}", style={"color": ui.COLOR["muted"]}),
        style={
            "padding": "12px 0",
            "border_bottom": f"1px solid {ui.COLOR['line']}",
            "overflow_wrap": "anywhere",
        },
    )


def audit_page() -> rx.Component:
    return ui.page(
        AUDIT_ROUTE,
        ui.heading("Audit log", "Who did what. Nothing here can be changed or removed."),
        ui.banner(AuditState.banner, AuditState.banner_is_error),
        rx.text(
            "This covers members, circles, announcements and satsang sessions. Moderation "
            "decisions are with each message in the review queue. Thoughts, examples and "
            "bhajan actions are not recorded here, and no reason is recorded yet.",
            style={"color": ui.COLOR["muted"], "margin_bottom": "16px"},
        ),
        _filters(),
        ui.card(
            rx.cond(
                AuditState.notice != "",
                rx.text(AuditState.notice, style={"font_weight": "700"}),
                rx.fragment(),
            ),
            rx.cond(
                AuditState.shown_total > 0,
                rx.box(
                    rx.text(
                        "Showing ",
                        AuditState.shown.length(),
                        " of ",
                        AuditState.shown_total,
                        " entries. Times are India time.",
                        style={"color": ui.COLOR["muted"]},
                    ),
                    rx.foreach(AuditState.shown, _entry),
                ),
                rx.text(AuditState.empty_message, style={"color": ui.COLOR["muted"]}),
            ),
            rx.cond(
                AuditState.shown_total > AuditState.shown.length(),
                rx.box(
                    ui.big_button("Show more", AuditState.show_more, primary=False),
                    margin_top="16px",
                ),
                rx.fragment(),
            ),
        ),
        rx.text(AuditState.source_label, style={"color": ui.COLOR["muted"], "font_size": "14px"}),
        on_mount=AuditState.load,
    )

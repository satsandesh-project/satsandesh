"""The weekly print page. Route `/digest`.

Pick a week and a language, press "Print this week", and the gateway's PDF (GET /admin/digest)
is downloaded. The admin opens it and prints it; large type is already in the file. Nothing is
sent to anyone from here.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import reflex as rx

from admin_console.org import ui
from admin_console.org.context import get_source
from admin_console.org.source import GatewayOrgSource
from admin_console.org.ui import COLOR
from admin_console.source import SourceError
from contracts.chat.mock.digest import _pdf as sample_pdf

DIGEST_ROUTE = "/digest"
WEEK_CHOICES = ["This week", "Last week", "2 weeks ago", "3 weeks ago"]
LANGUAGES = [("te", "తెలుగు"), ("hi", "हिन्दी"), ("en", "English")]
# Only used to name last week: the current week is left to the gateway, which knows the admin's
# own time zone. India's, the gateway's default, has no daylight saving, so a fixed offset is
# exact and needs no time zone database (the console's image and a Windows laptop may lack one).
ZONE = timezone(timedelta(hours=5, minutes=30))


def week_label(offset: int, now: datetime | None = None) -> str | None:
    """`None` for this week (the gateway picks it), else the ISO label `offset` weeks back."""
    if offset == 0:
        return None
    day = (now or datetime.now(ZONE)).date() - timedelta(days=7 * offset)
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def fetch_digest(week: str | None, language: str) -> tuple[bytes, str]:
    """(the PDF, its file name). Raises SourceError with words to show."""
    source = get_source()
    if not isinstance(source, GatewayOrgSource):
        name = f"satsandesh-digest-{week or 'this-week'}-{language}.pdf"
        return sample_pdf("Sample digest (no gateway connected)"), name
    params = {"language": language, **({"week": week} if week else {})}
    response = source._send("GET", "/admin/digest", params=params)
    found = re.search(r'filename="([^"]+)"', response.headers.get("content-disposition", ""))
    return response.content, found.group(1) if found else f"satsandesh-digest-{language}.pdf"


class DigestState(rx.State):
    language: str = "te"
    choice: str = WEEK_CHOICES[0]
    banner: str = ""
    banner_is_error: bool = False

    def set_language(self, code: str) -> None:
        self.language = code
        self.banner = ""

    def set_choice(self, choice: str) -> None:
        self.choice = choice
        self.banner = ""

    @rx.var
    def button_text(self) -> str:
        return "Print this week" if self.choice == WEEK_CHOICES[0] else f"Print: {self.choice}"

    def print_week(self):
        week = week_label(WEEK_CHOICES.index(self.choice))
        try:
            data, name = fetch_digest(week, self.language)
        except SourceError as exc:
            self.banner, self.banner_is_error = f"Could not make the page — {exc}", True
            return None
        self.banner, self.banner_is_error = (
            "Your page is ready. Open the downloaded file and print it.",
            False,
        )
        return rx.download(data=data, filename=name)


def _language_button(code: str, label: str) -> rx.Component:
    selected = DigestState.language == code
    return rx.button(
        label,
        on_click=DigestState.set_language(code),
        custom_attrs=ui.toggle_attrs(selected),
        style={
            "min_height": "56px",
            "font_size": "20px",
            "font_weight": "700",
            "border_radius": "12px",
            "cursor": "pointer",
            "background": rx.cond(selected, COLOR["green"], COLOR["card"]),
            "color": rx.cond(selected, "white", COLOR["green"]),
            "border": f"2px solid {COLOR['green']}",
        },
    )


def digest_page() -> rx.Component:
    return ui.page(
        DIGEST_ROUTE,
        ui.heading(
            "Print the week",
            "A large-type page of this week's announcements and thoughts, ready to print and "
            "hand out.",
        ),
        ui.card(
            ui.label("Which language should it be in?"),
            rx.flex(*[_language_button(c, n) for c, n in LANGUAGES], gap="12px", wrap="wrap"),
            ui.label("Which week?"),
            ui.select(WEEK_CHOICES, DigestState.choice, DigestState.set_choice, "Which week"),
            rx.box(style={"height": "16px"}),
            ui.big_button(DigestState.button_text, DigestState.print_week),
            ui.banner(DigestState.banner, DigestState.banner_is_error),
        ),
    )

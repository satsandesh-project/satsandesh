"""The Print page: what a click asks the gateway for, and what the admin is told."""

from __future__ import annotations

from datetime import datetime

import pytest
import reflex as rx
from admin_console import digest
from admin_console.org import context
from admin_console.org.source import FixtureOrgSource, GatewayOrgSource
from fastapi.testclient import TestClient

from contracts.chat.mock import app as mock_app

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=digest.ZONE)  # a Friday in week 2026-W51


@pytest.fixture(autouse=True)
def restore_source():
    yield
    context.set_source(None)


def _gateway(role: str) -> GatewayOrgSource:
    return GatewayOrgSource(
        "http://testserver",
        "token",
        headers={"X-Mock-Role": role},
        client=TestClient(mock_app.app),
    )


def test_this_week_is_left_to_the_gateway_and_earlier_weeks_are_named():
    assert digest.week_label(0, NOW) is None
    assert digest.week_label(1, NOW) == "2026-W50"
    assert digest.week_label(3, NOW) == "2026-W48"
    new_year = datetime(2026, 1, 3, tzinfo=digest.ZONE)
    assert digest.week_label(1, new_year) == "2025-W52"  # across the new year


def test_the_button_says_which_week_it_prints():
    state = digest.DigestState()
    assert state.button_text == "Print this week"

    state.set_choice("Last week")

    assert state.button_text == "Print: Last week"


def test_the_admin_downloads_the_pdf_the_gateway_makes():
    context.set_source(_gateway("admin"))
    state = digest.DigestState()
    state.set_language("hi")

    event = state.print_week()

    assert isinstance(event, rx.event.EventSpec)
    assert state.banner_is_error is False and "ready" in state.banner
    data, name = digest.fetch_digest("2026-W50", "hi")
    assert data.startswith(b"%PDF-") and name == "satsandesh-digest-2026-W50-hi.pdf"


def test_without_a_gateway_the_page_still_gives_a_sample_file():
    context.set_source(FixtureOrgSource())

    data, name = digest.fetch_digest(None, "te")

    assert data.startswith(b"%PDF-") and name.endswith("-te.pdf")


def test_a_refusal_is_said_plainly_and_nothing_is_downloaded():
    context.set_source(_gateway("moderator"))  # not a site admin
    state = digest.DigestState()

    event = state.print_week()

    assert event is None
    assert state.banner_is_error is True and state.banner.startswith("Could not make the page")


def test_the_page_renders_and_is_in_the_navigation():
    assert ("Print", digest.DIGEST_ROUTE) in digest.ui.NAV
    assert digest.digest_page().render()

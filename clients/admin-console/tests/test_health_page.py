"""The health page: what an admin reads for each answer from the gateway."""

from __future__ import annotations

import pytest
from admin_console import health
from admin_console.org import context
from admin_console.org.source import FixtureOrgSource, GatewayOrgSource
from fastapi.testclient import TestClient

from contracts.chat.mock import app as mock_app


@pytest.fixture(autouse=True)
def restore_source():
    yield
    context.set_source(None)


def _load(source):
    context.set_source(source)
    state = health.HealthState()
    state.load()
    return state


def _gateway(role: str):
    return GatewayOrgSource(
        "http://testserver",
        "token",
        headers={"X-Mock-Role": role},
        client=TestClient(mock_app.app),
    )


@pytest.mark.parametrize("source", [FixtureOrgSource(), _gateway("admin")], ids=["fix", "http"])
def test_every_figure_is_shown_with_a_word_for_its_colour(source) -> None:
    state = _load(source)

    assert state.verdict == "attention" and state.error == ""
    assert [c.title for c in state.cards] == list(health.TITLES.values())
    cards = {c.title: c for c in state.cards}
    assert cards["Longest wait for a moderator"].figure == "28 hours"
    assert cards["Longest wait for a moderator"].word == "Act now"
    assert cards["Held by mistake"].figure == "—"
    assert cards["Held by mistake"].word == "Not enough data"


def test_a_failed_check_clears_the_old_figures() -> None:
    state = _load(FixtureOrgSource())
    context.set_source(_gateway("moderator"))

    state.load()

    assert state.cards == [] and state.verdict == ""
    assert "Could not check the system" in state.error


def test_the_page_renders_and_is_in_the_navigation() -> None:
    assert ("Health", health.HEALTH_ROUTE) in health.ui.NAV
    assert "Check again" in str(health.health_page().render())

"""Review queue: filters, how long the oldest has waited, and the written policy."""

from __future__ import annotations

from pathlib import Path

import pytest
from admin_console import admin_console as review
from admin_console import queue_tools, taxonomy
from admin_console.org import ui
from admin_console.signin import access
from admin_console.source import FixtureQueueSource

ANY = queue_tools.ANY


@pytest.fixture
def state():
    review.set_source(FixtureQueueSource())
    loaded = review.State()
    loaded.load_queue()
    return loaded


def test_each_filter_narrows_the_list_and_they_combine(state) -> None:
    everything = len(state.rows)
    assert len(state.shown) == everything and not state.filtering
    state.set_filter_reason("D_DISPUTATIONAL")
    assert state.shown and {r.label for r in state.shown} == {"D_DISPUTATIONAL"}
    state.set_filter_where("user")
    assert state.filtering
    assert all(r.target == "user" and r.label == "D_DISPUTATIONAL" for r in state.shown)
    assert len(state.shown) < sum(r.label == "D_DISPUTATIONAL" for r in state.rows)
    state.clear_filters()
    assert len(state.shown) == everything


def test_holds_without_a_model_verdict_can_be_picked_out(state) -> None:
    state.set_filter_reason("degraded")
    assert state.shown and all(r.degraded for r in state.shown)


def test_only_languages_that_are_waiting_are_offered(state) -> None:
    assert set(state.languages) == {r.original_language for r in state.rows}
    state.set_filter_language("en")
    assert state.shown and {r.original_language for r in state.shown} == {"en"}


def test_the_count_says_how_much_is_hidden(state) -> None:
    state.set_filter_language("en")
    assert state.found == f"Showing {len(state.shown)} of {len(state.rows)} waiting."


def test_filtering_never_changes_the_list_itself(state) -> None:
    before = list(state.rows)
    state.set_filter_reason("E_HARMFUL")
    assert state.rows == before


def test_the_oldest_wait_is_over_everything_not_just_what_is_shown(state) -> None:
    oldest = min(state.rows, key=lambda r: r.sent_at)
    assert oldest.author in state.oldest and "waiting" in state.oldest
    state.set_filter_reason("nothing-matches")
    assert oldest.author in state.oldest


def test_an_empty_queue_has_no_oldest(state) -> None:
    state.rows = []
    assert state.oldest == ""


@pytest.mark.parametrize(
    ("seconds", "words"),
    [(-5, "just now"), (30, "just now"), (600, "10 minutes"), (3 * 86400, "3 days")],
)
def test_waiting_times_are_said_plainly(seconds, words) -> None:
    assert queue_tools.waited(seconds) == words


# -- the written policy --


def test_the_policy_in_the_repository_is_read_with_its_table() -> None:
    blocks = taxonomy.parse(taxonomy.read())
    table = next(b for b in blocks if b.kind == "table")
    assert table.rows[0].startswith("A ") and len(table.rows) == 5
    assert any(b.kind == "heading" and "Changelog" in b.text for b in blocks)


def test_marks_are_removed_but_underscored_names_stay() -> None:
    blocks = taxonomy.parse("_Draft_ of `D_DISPUTATIONAL` and **bold**\n")
    assert blocks[0].text == "Draft of D_DISPUTATIONAL and bold"


def test_a_missing_file_is_said_not_shown_empty(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("CONSOLE_TAXONOMY_FILE", str(tmp_path / "none.md"))
    state = taxonomy.PolicyState()
    state.load()
    assert state.blocks == [] and "could not be read" in state.problem


def test_the_policy_page_is_for_moderators_too_and_in_the_menu() -> None:
    assert "policy" in {r.strip("/") for r in review.app._unevaluated_pages}
    assert access.route_allowed("moderator", "/policy")
    assert access.state_allowed("moderator", "admin_console.taxonomy")
    assert ("Policy", "/policy") in ui.NAV
    assert taxonomy.policy_page().render() and review.index().render()


def test_the_image_carries_the_policy_file() -> None:
    root = Path(__file__).resolve().parents[1]
    assert "COPY docs/policy-taxonomy.md docs/" in (root / "Dockerfile").read_text("utf-8")
    ignore = (root / "Dockerfile.dockerignore").read_text("utf-8").splitlines()
    assert "docs/*" in ignore and "!docs/policy-taxonomy.md" in ignore and "docs/" not in ignore

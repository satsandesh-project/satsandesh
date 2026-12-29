"""Search and filters on the Members page: name, role, language and circle."""

from __future__ import annotations

import unicodedata

import pytest
from admin_console.org import context, members
from admin_console.org.source import FixtureOrgSource
from admin_console.source import SourceError

from contracts.chat.admin_org import AdminUserCreate


@pytest.fixture
def source():
    fixture = FixtureOrgSource()
    context.set_source(fixture)
    yield fixture
    context.set_source(None)


def opened() -> members.MembersState:
    state = members.MembersState()
    state.open_page()
    return state


def names(state) -> list[str]:
    return [row.name for row in state.shown]


def add(source, name: str, language: str = "te", role: str = "elder") -> None:
    source.create_user(AdminUserCreate(name=name, preferred_language=language, role=role))


def circle(state, name: str) -> str:
    return next(c.id for c in state.circles if c.name == name)


EVERYONE = ["Asha Rao", "Kamala Devi", "Ravi Teja"]


def test_with_nothing_chosen_everyone_is_shown(source) -> None:
    state = opened()
    assert names(state) == EVERYONE
    assert state.found == "3 people" and not state.filtering


@pytest.mark.parametrize("query", ["kamala", "  DEVI ", "ala De"])
def test_search_is_by_any_part_of_the_name(source, query) -> None:
    state = opened()
    state.set_query(query)
    assert names(state) == ["Kamala Devi"]
    assert state.found == "1 of 3 people" and state.filtering
    assert state.announced == "Showing 1 of 3 people."


def test_a_name_in_another_script_matches_however_it_was_typed(source) -> None:
    add(source, unicodedata.normalize("NFD", "José"))
    add(source, "కమల")
    state = opened()
    state.set_query("JOSÉ")
    assert len(state.shown) == 1
    state.set_query("కమ")
    assert names(state) == ["కమల"]


def test_role_and_language_narrow_together(source) -> None:
    state = opened()
    state.set_filter_role("elder")
    assert names(state) == ["Kamala Devi", "Ravi Teja"]
    state.set_filter_language("te")
    assert names(state) == ["Ravi Teja"]
    state.set_filter_role(members.ANY)
    state.set_filter_language(members.ANY)
    assert names(state) == EVERYONE


def test_only_the_languages_in_use_are_offered(source) -> None:
    assert [o.value for o in opened().language_options] == ["en", "hi", "te"]


def test_a_circle_shows_only_who_is_in_it(source) -> None:
    state = opened()
    state.set_filter_circle(circle(state, "Evening Satsang"))
    assert names(state) == ["Kamala Devi", "Ravi Teja"]
    state.set_filter_circle(members.ANY)
    assert names(state) == EVERYONE


def test_a_circle_that_cannot_be_read_is_not_shown_as_empty(source, monkeypatch) -> None:
    state = opened()

    def fail(circle_id):
        raise SourceError("the server did not answer")

    monkeypatch.setattr(source, "list_members", fail)
    state.set_filter_circle(circle(state, "Evening Satsang"))
    assert state.filter_circle == members.ANY and names(state) == EVERYONE
    assert state.banner_is_error and "circle" in state.banner


def test_a_made_up_circle_is_ignored(source) -> None:
    state = opened()
    state.set_filter_circle("not-a-circle")
    assert state.filter_circle == members.ANY and names(state) == EVERYONE


def test_no_match_is_said_and_one_press_clears(source) -> None:
    state = opened()
    state.set_query("nobody at all")
    assert state.shown == [] and state.found == "0 of 3 people"
    state.clear_filters()
    assert names(state) == EVERYONE and state.query == ""


def test_a_long_list_is_shown_a_part_at_a_time(source) -> None:
    for i in range(members.PAGE):
        add(source, f"Person {i:03}")
    state = opened()
    assert len(state.shown) == members.PAGE and state.hidden == 3
    state.show_more()
    assert len(state.shown) == members.PAGE + 3 and state.hidden == 0
    state.set_query("person")
    assert len(state.shown) == members.PAGE and state.hidden == 0


def test_a_change_keeps_the_filters_and_opening_the_page_clears_them(source) -> None:
    state = opened()
    state.set_filter_circle(circle(state, "Evening Satsang"))
    state.set_query("ravi")
    ravi = state.shown[0]
    state.change_role(ravi.id, "moderator")
    assert names(state) == ["Ravi Teja"]
    state.open_page()
    assert names(state) == EVERYONE and state.filter_circle == members.ANY


def test_the_page_draws_the_controls(source) -> None:
    drawn = str(members.members_page().render())
    for label in ("Search by name", "Filter by role", "Filter by language", "Filter by circle"):
        assert label in drawn

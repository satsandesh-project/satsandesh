"""Changing many people's circle at once: add, take out, move or merge, each previewed."""

from __future__ import annotations

import pytest
from admin_console import admin_console as review
from admin_console.org import bulk, context
from admin_console.org.source import FixtureOrgSource
from admin_console.signin import access, guard
from admin_console.source import SourceError

from contracts.chat.admin_org import AdminCircleCreate, AdminUserCreate
from contracts.chat.circles import MembershipRole

SATSANG, NOTICES = "Evening Satsang", "Notices"


@pytest.fixture
def source():
    fixture = FixtureOrgSource()
    fixture.create_circle(AdminCircleCreate(name="Morning"))
    context.set_source(fixture)
    yield fixture
    context.set_source(None)


def circle(source, name: str) -> str:
    return next(c.id for c in source.list_circles() if c.name == name)


def roles(source, name: str) -> dict[str, str]:
    return {m.name: m.role.value for m in source.list_members(circle(source, name))}


def opened(source, mode: str, circle_name: str, target: str = "") -> bulk.BulkState:
    state = bulk.BulkState()
    state.open_page()
    state.set_mode(mode)
    state.set_circle(circle(source, circle_name))
    if target:
        state.set_target(circle(source, target))
    return state


def tick(state, *names: str) -> None:
    for person in state.people:
        if person.name in names:
            state.toggle(person.id, True)


def apply(state, word: str = "") -> None:
    state.review()
    state.set_typed(word)
    state.apply()


def ravi(source) -> str:
    return next(u.id for u in source.list_users() if u.name == "Ravi Teja")


def make_moderator(source) -> None:
    source.set_member_role(circle(source, SATSANG), ravi(source), MembershipRole.MODERATOR)


def fail(*args):
    raise SourceError("the server did not answer")


# -- add and take out --


def test_adding_offers_only_those_not_in_and_shows_first(source) -> None:
    state = opened(source, "add", SATSANG)
    assert [p.name for p in state.people] == ["Asha Rao"]
    tick(state, "Asha Rao")
    state.review()
    assert "1 person" in " ".join(state.preview) and "Asha Rao" not in roles(source, SATSANG)
    state.apply()
    assert roles(source, SATSANG)["Asha Rao"] == "member"
    assert state.results == ["Asha Rao: added"]


def test_taking_out_needs_the_word_and_can_all_be_put_back(source) -> None:
    make_moderator(source)
    state = opened(source, "remove", SATSANG)
    state.tick_all()
    apply(state, "yes")
    assert len(roles(source, SATSANG)) == 2 and "type" in state.problem.lower()
    apply(state, "remove")
    assert roles(source, SATSANG) == {}
    assert state.undo_label
    state.undo()
    assert roles(source, SATSANG) == {"Kamala Devi": "member", "Ravi Teja": "moderator"}
    assert state.undo_label == ""


# -- move and merge --


def test_a_move_says_what_will_happen_before_it_does(source) -> None:
    make_moderator(source)
    state = opened(source, "move", SATSANG, NOTICES)
    state.tick_all()
    state.review()
    said = " ".join(state.preview)
    for words in (
        "already in “Notices”",
        "Messages already sent stay",
        "empties",
        "only moderators and admins can post",
    ):
        assert words in said
    assert len(roles(source, SATSANG)) == 2


def test_moving_everyone_merges_and_keeps_roles(source) -> None:
    make_moderator(source)
    state = opened(source, "move", SATSANG, "Morning")
    state.tick_all()
    apply(state, "move")
    assert roles(source, SATSANG) == {}
    assert roles(source, "Morning") == {"Kamala Devi": "member", "Ravi Teja": "moderator"}


def test_undoing_a_move_leaves_those_who_were_already_there(source) -> None:
    source.add_member(circle(source, "Morning"), ravi(source), MembershipRole.MEMBER)
    state = opened(source, "move", SATSANG, "Morning")
    state.tick_all()
    apply(state, "move")
    state.undo()
    assert set(roles(source, SATSANG)) == {"Kamala Devi", "Ravi Teja"}
    assert set(roles(source, "Morning")) == {"Ravi Teja"}


def test_nobody_is_taken_out_who_could_not_be_put_into_the_new_circle(source, monkeypatch) -> None:
    state = opened(source, "move", SATSANG, "Morning")
    state.tick_all()
    monkeypatch.setattr(source, "add_member", fail)
    apply(state, "move")
    assert len(roles(source, SATSANG)) == 2
    assert all("not moved" in line for line in state.results) and state.undo_label == ""


def test_it_stops_after_three_failures_and_says_who_was_not_tried(source, monkeypatch) -> None:
    for i in range(4):
        source.create_user(AdminUserCreate(name=f"P{i}", circle_ids=[circle(source, "Morning")]))
    state = opened(source, "remove", "Morning")
    state.tick_all()
    monkeypatch.setattr(source, "remove_member", fail)
    apply(state, "remove")
    assert ["not removed" in line for line in state.results] == [True, True, True, False]
    assert "not tried" in state.results[3]


# -- guards --


def test_if_the_circle_changed_since_the_preview_nothing_happens(source) -> None:
    state = opened(source, "remove", SATSANG)
    state.tick_all()
    state.review()
    source.remove_member(circle(source, SATSANG), ravi(source))
    state.set_typed("remove")
    state.apply()
    assert "changed" in state.problem and "Kamala Devi" in roles(source, SATSANG)


@pytest.mark.parametrize(
    ("mode", "target", "why"),
    [("remove", "", "Tick"), ("move", "", "Choose"), ("move", SATSANG, "Choose")],
)
def test_an_incomplete_choice_is_said(source, mode, target, why) -> None:
    state = opened(source, mode, SATSANG, target)
    if mode == "move":
        state.tick_all()
    state.review()
    assert why in state.problem and state.preview == []


def test_changing_anything_throws_the_preview_away(source) -> None:
    state = opened(source, "remove", SATSANG)
    state.tick_all()
    state.review()
    state.toggle(ravi(source), False)
    assert state.preview == []
    state.set_typed("remove")
    state.apply()
    assert len(roles(source, SATSANG)) == 2


def test_the_search_narrows_and_tick_all_takes_only_what_is_shown(source) -> None:
    state = opened(source, "remove", SATSANG)
    state.set_query("kam")
    assert [p.name for p in state.shown] == ["Kamala Devi"]
    state.tick_all()
    state.set_query("")
    assert [p.ticked for p in state.people] == [True, False]


def test_a_server_that_refuses_shows_and_changes_nothing(source, monkeypatch) -> None:
    state = opened(source, "remove", SATSANG)
    state.tick_all()
    state.review()
    monkeypatch.setattr(source, "list_members", fail)
    state.set_typed("remove")
    state.apply()
    assert "did not answer" in state.problem
    monkeypatch.undo()
    assert len(roles(source, SATSANG)) == 2


def test_the_page_is_for_admins_and_asks_for_the_passphrase() -> None:
    assert "circles/bulk" in {r.strip("/") for r in review.app._unevaluated_pages}
    assert not access.state_allowed("moderator", "admin_console.org.bulk")
    assert not access.route_allowed("moderator", "/circles/bulk")
    assert {("BulkState", "apply"), ("BulkState", "undo")} <= guard.DANGEROUS
    assert bulk.bulk_page().render()

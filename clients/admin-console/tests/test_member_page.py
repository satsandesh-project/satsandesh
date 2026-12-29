"""One member's page: who they are, their circles, and what admins have done for them."""

from __future__ import annotations

import pytest
from admin_console import admin_console as review
from admin_console.org import context, member
from admin_console.org.source import FixtureOrgSource
from admin_console.signin import access
from admin_console.source import SourceError

from contracts.chat.admin_org import AdminUserCreate, SiteRole


@pytest.fixture
def source():
    fixture = FixtureOrgSource()
    context.set_source(fixture)
    yield fixture
    context.set_source(None)


def who(source, name: str) -> str:
    return next(u.id for u in source.list_users() if u.name == name)


def shown(person_id: str) -> member.MemberState:
    state = member.MemberState()
    state.show(person_id)
    return state


def fail(*args, **kwargs):
    raise SourceError("the server did not answer")


def test_it_shows_who_they_are_and_their_circles(source) -> None:
    state = shown(who(source, "Ravi Teja"))
    assert state.name == "Ravi Teja" and state.role == "elder" and state.problem == ""
    assert state.language_code == "te" and state.joined
    assert [c.name for c in state.circles] == ["Evening Satsang", "Notices"]
    assert state.circles_note == ""


def test_someone_in_no_circle_is_said_to_be_in_none(source) -> None:
    state = shown(who(source, "Asha Rao"))
    assert [c.name for c in state.circles] == ["Notices"]
    source.create_user(AdminUserCreate(name="Meena"))
    assert shown(who(source, "Meena")).circles_note == "Not in any circle."


def test_history_is_only_what_was_done_to_this_person(source) -> None:
    ravi, kamala = who(source, "Ravi Teja"), who(source, "Kamala Devi")
    source.set_user_role(ravi, SiteRole.MODERATOR)
    source.set_user_role(kamala, SiteRole.MODERATOR)
    group = source.list_circles()[0].id
    source.remove_member(group, ravi)
    state = shown(ravi)
    assert len(state.history) == 2
    assert "Removed someone from a circle" in state.history[0]  # newest first
    assert "elder → moderator" in state.history[1]


def test_an_unknown_person_shows_nothing(source) -> None:
    state = shown("nobody")
    assert state.name == "" and "no member" in state.problem


def test_a_second_visit_never_shows_the_last_person(source) -> None:
    state = shown(who(source, "Ravi Teja"))
    state.show("nobody")
    assert state.name == "" and state.circles == [] and state.history == []


def test_someone_the_server_refuses_sees_nothing(source, monkeypatch) -> None:
    ravi = who(source, "Ravi Teja")
    monkeypatch.setattr(source, "list_users", fail)
    state = shown(ravi)
    assert state.name == "" and "did not answer" in state.problem


def test_circles_or_history_that_cannot_be_read_are_not_shown_as_empty(source, monkeypatch) -> None:
    ravi = who(source, "Ravi Teja")
    monkeypatch.setattr(source, "list_members", fail)
    monkeypatch.setattr(source, "list_all_actions", fail)
    state = shown(ravi)
    assert state.name == "Ravi Teja"
    assert "Could not see" in state.circles_note
    assert "Could not read" in state.history_note


def test_the_list_links_to_the_page(source) -> None:
    from admin_console.org import members

    assert "/members/" in str(members.members_page().render())


def test_the_page_is_for_admins_and_says_what_it_cannot_show() -> None:
    routes = {r.strip("/") for r in review.app._unevaluated_pages}
    assert "members/[person_id]" in routes
    assert not access.state_allowed("moderator", "admin_console.org.member")
    assert not access.route_allowed("moderator", "/members/abc")
    drawn = str(member.member_page().render())
    for words in ("messages are private", "old phone", "Sign in a phone"):
        assert words in drawn

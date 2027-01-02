"""
The confirm step for dangerous actions (admin_console/confirm.py), first used for taking
someone out of a circle: see who is affected, type a word, and undo afterwards.
"""

from __future__ import annotations

import pytest
from admin_console import confirm
from admin_console.org import circles, context
from admin_console.org.source import FixtureOrgSource
from admin_console.source import SourceError

from contracts.chat.circles import MembershipRole


@pytest.fixture
def source():
    fresh = FixtureOrgSource()
    context.set_source(fresh)
    yield fresh
    context.set_source(None)


def _open(source, name="Evening Satsang") -> circles.CirclesState:
    state = circles.CirclesState()
    state.load()
    state.open_circle(next(c for c in state.circles if c.name == name).id)
    return state


def _ids(state) -> set[str]:
    return {m.user_id for m in state.members}


def _remove(state, user_id: str) -> None:
    state.ask_remove(user_id)
    state.set_confirm_text("remove")
    state.confirm_remove()


@pytest.mark.parametrize("typed", ["remove", " Remove ", "REMOVE"])
def test_the_word_is_accepted_however_it_is_capitalised(typed) -> None:
    assert confirm.matches(typed, "remove")


@pytest.mark.parametrize("typed", ["", "remov", "remove them", "yes"])
def test_anything_else_is_not(typed) -> None:
    assert not confirm.matches(typed, "remove")


def test_asking_says_who_is_affected_and_how(source) -> None:
    state = _open(source)
    person, count = state.members[0], len(state.members)

    state.ask_remove(person.user_id)

    preview = " ".join(state.remove_preview)
    assert person.name in preview and "Evening Satsang" in preview
    assert f"{count - 1} " in preview, "how many people are left"
    assert "stay in the community" in preview
    assert person.user_id in _ids(state), "asking removes no one"


def test_a_circle_moderator_is_pointed_out(source) -> None:
    state = _open(source)
    person = state.members[0]
    state.change_member_role(person.user_id, "moderator")
    state.ask_remove(person.user_id)
    assert "moderator of this circle" in " ".join(state.remove_preview)


@pytest.mark.parametrize("typed", ["", "yes"])
def test_nothing_happens_without_the_word(source, typed) -> None:
    state = _open(source)
    person = state.members[0]
    state.ask_remove(person.user_id)
    state.set_confirm_text(typed)

    state.confirm_remove()

    assert person.user_id in {m.user_id for m in source.list_members(state.selected_id)}
    assert state.pending_remove_id == person.user_id and "remove" in state.confirm_problem


def test_the_word_never_carries_over_to_another_person(source) -> None:
    state = _open(source)
    first, second = state.members[0], state.members[1]
    state.ask_remove(first.user_id)
    state.set_confirm_text("remove")

    state.ask_remove(second.user_id)

    assert state.confirm_text == "" and state.confirm_problem == ""


def test_undo_puts_them_back_with_the_same_role_and_both_are_logged(source) -> None:
    state = _open(source)
    person = state.members[0]
    state.change_member_role(person.user_id, "moderator")

    state.ask_remove(person.user_id)
    state.set_confirm_text("remove")
    assert state.confirm_remove() is not None, "scrolls up to the message and the undo"
    assert person.user_id not in _ids(state)
    assert person.name in state.undo_label and "Evening Satsang" in state.undo_label

    state.undo_remove()

    back = next(m for m in state.members if m.user_id == person.user_id)
    assert back.role == "moderator" and state.undo_label == ""
    assert [a.action.value for a in source.list_actions(2)] == ["member.add", "member.remove"]


def test_undo_still_works_after_another_circle_is_opened(source) -> None:
    state = _open(source)
    circle_id, person = state.selected_id, state.members[0]
    _remove(state, person.user_id)
    state.open_circle(next(c for c in state.circles if c.name == "Notices").id)

    state.undo_remove()

    assert person.user_id in {m.user_id for m in source.list_members(circle_id)}


def test_a_failed_undo_can_be_tried_again(source, monkeypatch) -> None:
    state = _open(source)
    person = state.members[0]
    _remove(state, person.user_id)

    def down(*_):
        raise SourceError("Could not reach the gateway.")

    monkeypatch.setattr(source, "add_member", down)
    state.undo_remove()

    assert state.banner_is_error and state.undo_label != ""


def test_undo_says_so_if_they_are_already_back_with_another_role(source) -> None:
    state = _open(source)
    circle_id, person = state.selected_id, state.members[0]
    state.change_member_role(person.user_id, "moderator")
    _remove(state, person.user_id)
    source.add_member(circle_id, person.user_id, MembershipRole.MEMBER)  # another admin

    state.undo_remove()

    assert state.banner_is_error and "as member" in state.banner


def test_a_failed_removal_offers_no_undo(source, monkeypatch) -> None:
    state = _open(source)

    def down(*_):
        raise SourceError("Could not reach the gateway.")

    monkeypatch.setattr(source, "remove_member", down)
    _remove(state, state.members[0].user_id)

    assert state.banner_is_error and state.undo_label == ""


def test_coming_back_to_the_page_drops_a_half_done_removal_and_the_undo(source) -> None:
    state = _open(source)
    _remove(state, state.members[0].user_id)
    state.ask_remove(state.members[0].user_id)

    state.open_page()

    assert state.pending_remove_id == "" and state.undo_label == "" and state.confirm_text == ""


def test_the_confirm_box_names_its_field_and_buttons() -> None:
    panel = confirm.panel(
        lines=["line"],
        word="remove",
        value="",
        on_type=circles.CirclesState.set_confirm_text,
        problem="",
        confirm_label="Take them out",
        on_confirm=circles.CirclesState.confirm_remove,
        on_cancel=circles.CirclesState.cancel_remove,
    )
    text = str(panel.render())
    for part in ("Type remove to confirm", "Take them out", "No, keep them"):
        assert part in text

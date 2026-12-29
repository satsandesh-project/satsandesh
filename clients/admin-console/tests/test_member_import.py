"""Adding many members from a CSV file: checked first, then confirmed, and nothing silent."""

from __future__ import annotations

import pytest
from admin_console import admin_console as review
from admin_console.org import context, imports
from admin_console.org.source import FixtureOrgSource
from admin_console.signin import access, guard
from admin_console.source import SourceError


@pytest.fixture
def source():
    fixture = FixtureOrgSource()
    context.set_source(fixture)
    yield fixture
    context.set_source(None)


def checked(text: str) -> imports.ImportState:
    state = imports.ImportState()
    state.open_page()
    state.set_text(text)
    state.check()
    return state


def add(state, typed: str | None = None) -> None:
    state.set_typed(str(state.ready) if typed is None else typed)
    state.confirm()


def people(source) -> dict:
    return {u.name: u for u in source.list_users()}


GOOD = """name,language,role,circles
Meena Kumari,te,elder,Evening Satsang
Suresh,Hindi,moderator,"evening satsang; Notices"
Lakshmi,,,
"""


def test_checking_shows_what_would_happen_and_adds_nobody(source) -> None:
    state = checked(GOOD)
    assert state.problem == "" and state.ready == 3
    assert [r.name for r in state.rows] == ["Meena Kumari", "Suresh", "Lakshmi"]
    assert state.rows[1].detail == "Hindi, moderator, Evening Satsang, Notices"
    assert len(people(source)) == 3


def test_confirming_adds_them_with_their_circles(source) -> None:
    state = checked(GOOD)
    add(state)
    found = people(source)
    assert found["Suresh"].preferred_language == "hi"
    assert found["Suresh"].role.value == "moderator"
    assert found["Lakshmi"].preferred_language == "te"
    satsang = next(c for c in source.list_circles() if c.name == "Evening Satsang")
    assert {"Meena Kumari", "Suresh"} <= {m.name for m in source.list_members(satsang.id)}
    assert [r.status for r in state.rows] == ["Added"] * 3
    assert "3 people added" in state.done and state.ready == 0
    add(state, "3")  # a second press adds nobody again
    assert len(people(source)) == 6


@pytest.mark.parametrize("typed", ["", "2", "yes"])
def test_the_number_must_be_typed_to_confirm(source, typed) -> None:
    state = checked(GOOD)
    add(state, typed)
    assert "Type 3" in state.problem and len(people(source)) == 3


def test_a_name_already_on_the_list_is_left_out_unless_asked_for(source) -> None:
    state = checked("name\nravi teja\nNew Person\nnew person\n")
    assert [r.status for r in state.rows] == ["Left out", "Ready", "Left out"]
    assert "already a member" in state.rows[0].why
    assert "twice in the file" in state.rows[2].why
    state.set_include_known(True)
    assert state.ready == 3


@pytest.mark.parametrize(
    ("line", "why"),
    [
        (",te,elder,", "no name"),
        ("A,Klingon,elder,", "language"),
        ("A,te,king,", "role"),
        ("A,te,admin,", "administrator"),
        ("A,te,elder,No Such Circle", "No Such Circle"),
        ("A" * 121 + ",te,elder,", "120"),
        ("A,te,elder,,extra", "more values"),
    ],
)
def test_a_row_that_cannot_be_added_says_why(source, line, why) -> None:
    state = checked(f"name,language,role,circles\n{line}\nGood One,te,elder,\n")
    assert state.rows[0].status == "Problem" and why in state.rows[0].why
    assert state.ready == 1


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("", "nothing"),
        ("Meena,te\n", "name"),
        ("name,phone\nA,1\n", "phone"),
        ("name,name\nA,B\n", "twice"),
        ("name\n", "no people"),
        pytest.param("name\n" + "P\n" * (imports.MAX_ROWS + 1), "200", id="too-many"),
        ("name\nJos�\n", "UTF-8"),
        pytest.param("name\n" + "x" * imports.MAX_BYTES, "too big", id="too-big"),
    ],
)
def test_a_file_that_cannot_be_read_is_refused_whole(source, text, why) -> None:
    state = checked(text)
    assert why in state.problem and state.rows == [] and state.ready == 0


@pytest.mark.parametrize(
    "text",
    ["﻿name,language\nకమల,తెలుగు\n", "Name\tLanguage\nకమల\tte\n", "name;language\nకమల;te\n"],
)
def test_what_spreadsheets_save_and_paste_is_understood(source, text) -> None:
    state = checked(text)
    assert state.ready == 1 and state.rows[0].name == "కమల"


def test_a_chosen_file_is_checked_straight_away(source) -> None:
    state = imports.ImportState()
    state.open_page()
    state.load_file({"text": "name\nMeena\n"})
    assert state.ready == 1
    state.load_file({"error": "big"})
    assert "too big" in state.problem and state.rows == []


def test_if_the_list_changed_since_the_check_nothing_is_added(source) -> None:
    state = checked("name\nMeena\nSuresh\n")
    other = checked("name\nMeena\n")
    add(other)
    add(state, "2")
    assert "changed" in state.problem and state.ready == 1
    assert "Suresh" not in people(source)


def test_failures_are_listed_and_a_dead_server_is_not_hammered(source, monkeypatch) -> None:
    state = checked("name\n" + "".join(f"P{i}\n" for i in range(6)))
    real, calls = source.create_user, []

    def flaky(body):
        calls.append(body.name)
        if body.name == "P0":
            return real(body)
        raise SourceError("the server did not answer")

    monkeypatch.setattr(source, "create_user", flaky)
    add(state)
    assert calls == ["P0", "P1", "P2", "P3"]
    assert [r.status for r in state.rows] == ["Added", *["Failed"] * 3, "Not tried", "Not tried"]
    assert "1 person added" in state.done and "5 not added" in state.done


def test_someone_the_server_refuses_sees_and_adds_nothing(source, monkeypatch) -> None:
    state = checked("name\nMeena\n")

    def refuse():
        raise SourceError("not allowed")

    monkeypatch.setattr(source, "list_users", refuse)
    add(state, "1")
    assert "not allowed" in state.problem
    monkeypatch.undo()
    assert "Meena" not in people(source)


def test_the_page_is_for_admins_and_adding_asks_for_the_passphrase() -> None:
    assert "members/import" in {r.strip("/") for r in review.app._unevaluated_pages}
    assert not access.state_allowed("moderator", "admin_console.org.imports")
    assert not access.route_allowed("moderator", "/members/import")
    assert ("ImportState", "confirm") in guard.DANGEROUS
    drawn = str(imports.import_page().render())
    assert "Choose a CSV file" in drawn and "/_upload" not in drawn


def test_the_example_file_can_itself_be_checked(source) -> None:
    state = checked(imports.EXAMPLE)
    assert state.problem == "" and all(r.status != "Problem" for r in state.rows)

"""Saved messages, and one announcement to several chosen circles."""

from __future__ import annotations

import pytest
from admin_console.org import announce, context, templates
from admin_console.org.source import FixtureOrgSource
from admin_console.source import SourceError

from contracts.chat.admin_org import AdminCircleCreate
from contracts.chat.circles import CircleKind


@pytest.fixture(autouse=True)
def state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CONSOLE_STATE_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def source():
    fresh = FixtureOrgSource()
    for name in ("Youth", "Seva"):
        fresh.create_circle(AdminCircleCreate(name=name, kind=CircleKind.ANNOUNCEMENT))
    context.set_source(fresh)
    yield fresh
    context.set_source(None)


def page() -> announce.AnnounceState:
    state = announce.AnnounceState()
    state.load()
    return state


def pick(state, *names: str) -> None:
    for d in state.destinations:
        if d.name in names:
            state.set_target(d.id)


def write(state, text: str) -> None:
    state.set_text(text)
    state.check()


def sent_to(source) -> list[str]:
    names = {c.id: c.name for c in source.list_circles()}
    return sorted(names[circle_id] for _, circle_id in source._published)


# -- several circles --


def test_chosen_circles_get_it_and_the_others_do_not(source) -> None:
    state = page()
    pick(state, "Youth", "Seva")
    write(state, "Seva on Sunday.")
    assert "“Youth”" in state.target_words and "“Seva”" in state.target_words
    state.send()
    assert sent_to(source) == ["Seva", "Youth"]
    assert "Sent to 2 circles" in state.banner and state.text == ""


def test_pressing_a_chosen_circle_again_drops_it_and_nobody_is_not_everyone(source) -> None:
    state = page()
    pick(state, "Youth")
    pick(state, "Youth")
    write(state, "hello")
    assert state.banner_is_error and "Choose who" in state.banner and not state.reviewing
    state.set_target(announce.EVERYONE)
    write(state, "hello")
    assert state.reviewing and state.picked == [announce.EVERYONE]


def test_when_one_circle_fails_the_rest_is_kept_and_nothing_is_posted_twice(
    source, monkeypatch
) -> None:
    state = page()
    pick(state, "Youth", "Seva")
    write(state, "Seva on Sunday.")
    request_id, real = state.request_id, source.publish_announcement
    calls: list = []

    def flaky(body):
        calls.append(body)
        if len(calls) == 2:
            raise SourceError("The gateway did not answer.")
        return real(body)

    monkeypatch.setattr(source, "publish_announcement", flaky)
    state.send()
    assert state.banner_is_error and "Sent to “" in state.banner and "Not sent" in state.banner
    assert state.text and state.request_id == request_id and len(state.picked) == 1
    state.send()
    assert sent_to(source) == ["Seva", "Youth"] and len(calls) == 3
    assert {str(c.client_msg_id) for c in calls} == {request_id}


def test_after_a_part_send_editing_leaves_only_the_unsent_circle(source, monkeypatch) -> None:
    state = page()
    pick(state, "Youth", "Seva")
    write(state, "first")
    real = source.publish_announcement
    done: list = []

    def flaky(body):
        if done:
            raise SourceError("no answer")
        done.append(body.circle_id)
        return real(body)

    monkeypatch.setattr(source, "publish_announcement", flaky)
    state.send()
    state.set_text("second")
    assert len(state.picked) == 1 and done[0] not in state.picked


def test_a_circle_removed_meanwhile_is_dropped_from_the_choice(source) -> None:
    state = page()
    pick(state, "Youth")
    source._circles.pop(state.picked[0])
    state.load()
    assert state.picked == []


# -- saved messages --


def save(state, name: str, text: str) -> None:
    state.set_text(text)
    state.set_template_name(name)
    state.save_template()


def test_a_saved_message_can_be_used_again(source) -> None:
    state = page()
    state.set_language("te")
    save(state, "  Sunday satsang ", "Satsang at 6.")
    again = page()
    assert [t.name for t in again.templates] == ["Sunday satsang"]
    again.use_template("Sunday satsang")
    assert (again.text, again.language) == ("Satsang at 6.", "te")
    assert not again.reviewing, "it still has to be checked before sending"


def test_using_one_does_not_silently_replace_what_was_written(source) -> None:
    state = page()
    save(state, "A", "saved words")
    state.set_text("my own words")
    state.use_template("A")
    assert state.text == "my own words" and "replaces" in state.banner
    state.use_template("A")
    assert state.text == "saved words"


def test_saving_over_a_name_asks_first_and_the_old_words_are_kept(source) -> None:
    state = page()
    save(state, "A", "old")
    save(state, "a", "new")
    assert "already" in state.banner and state.templates[0].text == "old"
    state.save_template()
    assert [t.text for t in state.templates] == ["new"]
    assert [row[1] for row in templates.history()] == ["old", "new"]


def test_removing_one_asks_first_and_is_recorded(source) -> None:
    state = page()
    save(state, "A", "words")
    state.ask_remove_template("A")
    assert state.templates and state.pending_remove == "A"
    state.remove_template()
    assert state.templates == []
    assert [row[3] for row in templates.history()] == [False, True]
    assert all(row[2] for row in templates.history()), "who did it"


@pytest.mark.parametrize(
    ("name", "text", "why"),
    [("", "words", "name"), ("A", "  ", "Write"), ("n" * 61, "words", "name")],
    ids=["no-name", "no-text", "long-name"],
)
def test_an_incomplete_template_is_not_saved(source, name, text, why) -> None:
    state = page()
    save(state, name, text)
    assert state.banner_is_error and why in state.banner and state.templates == []


def test_a_store_that_cannot_be_written_is_said(source, state_dir) -> None:
    (state_dir / "templates.db").write_text("not a database " * 100)
    state = page()
    save(state, "A", "words")
    assert state.banner_is_error and "saved messages" in state.banner


def test_the_page_builds(source) -> None:
    assert announce.announce_page().render()

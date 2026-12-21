"""The review queue speaks plainly: a volunteer is not asked to know what a "pivot" is."""

from __future__ import annotations

from admin_console import admin_console as queue

from contracts.ai.moderation import ModerationAction, ModerationLabel

JARGON = ("classifier", "pivot", "exemplar", "pipeline", "verdict", "failed closed", "audit trail")


def _text(component) -> str:
    return str(component.render())


def _words_on_screen(component) -> str:
    """Only the words written in the code, not the names of the data they sit beside: every piece of
    text that is a plain string, all the way down the component tree."""
    found = []

    def walk(node) -> None:
        for child in getattr(node, "children", []):
            walk(child)
        shown = str(getattr(node, "contents", ""))
        if shown.startswith('"') and shown.endswith('"'):
            found.append(shown.strip('"'))

    walk(component)
    return " ".join(found)


def test_every_code_the_filter_can_give_has_plain_words():
    assert set(queue.LABEL_WORDS) == {label.value for label in ModerationLabel}
    assert set(queue.ACTION_WORDS) == {action.value for action in ModerationAction}
    assert set(queue.ACTOR_WORDS) == {"classifier", "moderator", "system"}


def test_the_plain_words_hold_no_codes_or_jargon():
    for table in (queue.LABEL_WORDS, queue.ACTION_WORDS, queue.ACTOR_WORDS):
        for words in table.values():
            assert "_" not in words and words[0].isupper()
            assert not any(term in words.lower() for term in JARGON)


def test_the_review_screen_has_no_jargon_in_its_own_words():
    text = _words_on_screen(queue.detail(queue.State.rows[0])).lower()
    assert "the filter could not read this message" in text  # the check found words at all
    for term in JARGON:
        assert term not in text, term


def test_the_queue_list_and_empty_state_have_no_jargon():
    text = (
        _words_on_screen(queue.queue_row(queue.State.rows[0]))
        + _words_on_screen(queue._empty_queue())
    ).lower()
    assert "look for new ones" in text
    for term in JARGON:
        assert term not in text, term


def test_the_decision_buttons_say_what_they_do():
    text = _words_on_screen(queue.detail(queue.State.rows[0]))
    assert "Release lets the message through" in text
    assert "Release, and allow this sentence from now on" in text
    assert "optional" in _text(queue.detail(queue.State.rows[0]))  # the note box says so


def test_the_tile_is_named_as_the_health_page_names_it():
    assert "Held by mistake" in _text(queue.false_hold_tile())


def test_an_unknown_code_is_shown_as_it_is_not_hidden():
    from admin_console.admin_console import _words

    assert "UNKNOWN" in str(_words("UNKNOWN", queue.LABEL_WORDS))

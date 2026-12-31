"""The festival and event calendar's payloads (contracts/chat/events.py).

Golden fixtures (one canonical example each; they fail if a field drifts without a version bump), then
the rules the models enforce themselves.
"""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from contracts.chat.common import CONTRACTS_VERSION
from contracts.chat.events import (
    IST,
    MAX_LIST_DAYS,
    MAX_REMINDER_LENGTH,
    MAX_TITLE_LENGTH,
    EventAdminList,
    EventAdminOut,
    EventCreate,
    EventList,
    EventOut,
    EventPublish,
    EventTitles,
    EventUpdate,
    default_reminder_due_at,
    event_over_at,
    reminder_window_closes_at,
)
from pydantic import ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"

MODELS_BY_FIXTURE = {
    "event_create.json": EventCreate,
    "event_update.json": EventUpdate,
    "event_publish.json": EventPublish,
    "event_admin_out.json": EventAdminOut,
    "event_admin_list.json": EventAdminList,
    "event_out.json": EventOut,
    "event_list.json": EventList,
}


@pytest.mark.parametrize(("filename", "model"), MODELS_BY_FIXTURE.items())
def test_golden_fixture_round_trips(filename, model):
    raw = json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))
    assert raw["contract_version"] == CONTRACTS_VERSION
    # A patch dumps only what was sent: an unset field dumped as null would mean "clear it".
    dumped = model.model_validate(raw).model_dump(mode="json", exclude_unset=model is EventUpdate)
    assert dumped == raw


def _create(**over):
    body = {
        "date": "2027-01-14",
        "titles": {"en": "Sankranti"},
        "reminder_text": "Tomorrow is Sankranti. Please join the prayer at six in the evening.",
    }
    return EventCreate.model_validate({**body, **over})


def test_only_english_is_required_and_blank_others_mean_none():
    made = _create(titles={"en": "  Sankranti  ", "te": "   ", "hi": None}, place="  ")
    assert made.titles == EventTitles(en="Sankranti", te=None, hi=None)
    assert made.place is None and made.start_time is None and made.circle_id is None


@pytest.mark.parametrize(
    "bad",
    [
        {"titles": {"te": "సంక్రాంతి"}},
        {"titles": {"en": "   "}},
        {"titles": {"en": "x" * (MAX_TITLE_LENGTH + 1)}},
        {"titles": {"en": "ok", "hi": "x" * (MAX_TITLE_LENGTH + 1)}},
        {"reminder_text": "  "},
        {"reminder_text": "x" * (MAX_REMINDER_LENGTH + 1)},
        {"date": "14-01-2027"},
        {"start_time": "25:00"},
        {"reminder_due_at": "2027-01-13T18:00:00"},  # no time zone
    ],
)
def test_bad_events_are_refused(bad):
    with pytest.raises(ValidationError):
        _create(**bad)


def test_the_longest_title_and_reminder_are_accepted():
    _create(titles={"en": "x" * MAX_TITLE_LENGTH}, reminder_text="y" * MAX_REMINDER_LENGTH)


def test_an_update_says_what_was_omitted_and_what_was_cleared():
    update = EventUpdate.model_validate({"place": None, "titles": {"te": None, "hi": "संक्रांति"}})
    assert update.model_fields_set >= {"place", "titles"}
    assert "start_time" not in update.model_fields_set and update.place is None
    assert update.titles.model_fields_set == {"te", "hi"}


@pytest.mark.parametrize(
    "bad", [{"date": None}, {"reminder_text": None}, {"titles": None}, {"titles": {"en": None}}]
)
def test_what_an_event_cannot_be_without_cannot_be_cleared(bad):
    with pytest.raises(ValidationError):
        EventUpdate.model_validate(bad)


def test_publish_takes_a_strict_bool_defaulting_to_no():
    assert EventPublish.model_validate({}).accept_missing_audio is False
    for bad in ("yes", 1, None):
        with pytest.raises(ValidationError):
            EventPublish.model_validate({"accept_missing_audio": bad})


def test_an_elder_is_never_given_a_draft():
    base = {"id": "e1", "date": "2027-01-14", "title": "Sankranti", "status": "draft"}
    with pytest.raises(ValidationError):
        EventOut.model_validate(base)
    EventOut.model_validate({**base, "status": "cancelled"})


def test_admin_and_elder_shapes_are_different_models():
    assert set(EventOut.model_fields) == {
        "contract_version", "id", "date", "start_time", "title", "place", "status", "reminder",
    }  # fmt: skip
    admin_only = {"reminder_text", "reminder_due_at", "languages", "reminder_state", "created_by"}
    assert admin_only <= set(EventAdminOut.model_fields)


def test_the_default_reminder_is_6pm_in_india_the_day_before():
    due = default_reminder_due_at(date(2027, 1, 14))
    assert due.utcoffset().total_seconds() == 5.5 * 3600
    assert due.astimezone(UTC) == datetime(2027, 1, 13, 12, 30, tzinfo=UTC)
    assert default_reminder_due_at(date(2027, 1, 1)).date() == date(2026, 12, 31)


def test_an_event_is_over_at_midnight_in_india_after_its_day():
    over = event_over_at(date(2027, 1, 14))
    assert over.astimezone(UTC) == datetime(2027, 1, 14, 18, 30, tzinfo=UTC)


def test_an_elder_may_ask_for_at_most_62_days():
    assert MAX_LIST_DAYS == 62


@pytest.mark.parametrize(
    "due,closes",
    [
        # the evening before: the midnight that ends that evening
        (datetime(2027, 1, 13, 18, 0, tzinfo=IST), datetime(2027, 1, 14, 0, 0, tzinfo=IST)),
        # on the day itself: when the event is over, which is the same midnight
        (datetime(2027, 1, 14, 7, 0, tzinfo=IST), datetime(2027, 1, 15, 0, 0, tzinfo=IST)),
        # days ahead: still only its own day
        (datetime(2027, 1, 10, 9, 0, tzinfo=IST), datetime(2027, 1, 11, 0, 0, tzinfo=IST)),
        # given in UTC, where it is still the 13th: in India it is the 14th
        (datetime(2027, 1, 13, 20, 0, tzinfo=UTC), datetime(2027, 1, 15, 0, 0, tzinfo=IST)),
    ],
)
def test_a_reminder_can_be_sent_until_its_own_day_ends_in_india(due, closes):
    assert reminder_window_closes_at(due, date(2027, 1, 14)) == closes

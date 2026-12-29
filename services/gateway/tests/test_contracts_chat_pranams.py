"""The Pranam Wall shapes (contracts/chat/pranams.py). Decisions 71 to 80, OPEN_QUESTIONS Week 15."""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from contracts.chat import pranams
from contracts.chat.common import CONTRACTS_VERSION, AudioFormat, MediaRef
from contracts.chat.moderation import ModerationAction, ModerationLabel
from contracts.chat.pranams import (
    LIVE_PRANAM_STATUSES,
    MAX_PRANAM_AUDIO_MS,
    MIN_PRANAM_AUDIO_MS,
    MyPranam,
    MyPranamState,
    PranamAdvice,
    PranamAnnouncement,
    PranamAnnouncementList,
    PranamApprove,
    PranamCreate,
    PranamReason,
    PranamReasonIn,
    PranamReviewItem,
    PranamReviewList,
    PranamStatus,
    PranamTile,
    PranamWall,
    PranamWords,
    ReviewedAnnouncement,
    ReviewState,
    my_state_of,
)
from pydantic import BaseModel, ValidationError

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"


def _media(duration_ms: int | None) -> MediaRef:
    return MediaRef(uri="media:example", format=AudioFormat.WEBM_OPUS, duration_ms=duration_ms)


def _create(duration_ms: int | None = 4000, **extra) -> PranamCreate:
    values = {"media_ref": _media(duration_ms), "client_request_id": uuid.uuid4(), **extra}
    return PranamCreate(**values)


def _review(**extra) -> PranamReviewItem:
    values = {
        "id": "p1",
        "state": ReviewState.WAITING,
        "display_name": "Lakshmi",
        "seconds": 4,
        "sent_at": NOW,
        "shown_at": None,
        "words": None,
        "is_mine": False,
        "announcement": ReviewedAnnouncement(
            message_id="m1", text="Satsang on Sunday", language="en", published_at=NOW
        ),
        **extra,
    }
    return PranamReviewItem(**values)


def test_the_version_names_this_shape() -> None:
    assert CONTRACTS_VERSION == "0.35.0"


@pytest.mark.parametrize("duration", [MIN_PRANAM_AUDIO_MS, MAX_PRANAM_AUDIO_MS])
def test_a_pranam_of_one_to_fifteen_seconds_is_accepted(duration: int) -> None:
    assert _create(duration).media_ref.duration_ms == duration


@pytest.mark.parametrize("duration", [None, 0, MIN_PRANAM_AUDIO_MS - 1, MAX_PRANAM_AUDIO_MS + 1])
def test_a_missing_or_out_of_range_length_is_refused(duration: int | None) -> None:
    with pytest.raises(ValidationError):
        _create(duration)


def test_the_limits_are_one_and_fifteen_seconds() -> None:
    assert (MIN_PRANAM_AUDIO_MS, MAX_PRANAM_AUDIO_MS) == (1_000, 15_000)


def test_a_pranam_is_voice_only_and_needs_a_request_id() -> None:
    assert "text" not in PranamCreate.model_fields
    with pytest.raises(ValidationError):
        PranamCreate(media_ref=_media(4000))
    with pytest.raises(ValidationError):
        PranamCreate(client_request_id=uuid.uuid4())


def test_the_source_language_is_a_bare_subtag() -> None:
    assert _create(source_lang="te").source_lang == "te"
    with pytest.raises(ValidationError):
        _create(source_lang="te-IN")


@pytest.mark.parametrize("value", [None, "yes", 1])
def test_approving_says_plainly_whether_the_words_are_shown(value: object) -> None:
    with pytest.raises(ValidationError):
        PranamApprove(show_words=value)


def test_the_reasons_are_a_short_fixed_list() -> None:
    assert [r.value for r in PranamReason] == [
        "unclear",
        "not_a_pranam",
        "hurtful",
        "private_details",
        "other",
    ]
    with pytest.raises(ValidationError):
        PranamReasonIn(reason="because I said so")


def test_every_stored_status_maps_to_one_of_four_words_for_the_elder() -> None:
    assert {s.value: my_state_of(s).value for s in PranamStatus} == {
        "received": "being_checked",
        "waiting": "being_checked",
        "shown": "on_the_wall",
        "declined": "not_put_on_the_wall",
        "removed": "not_put_on_the_wall",
        "withdrawn": "taken_back",
    }
    assert len(MyPranamState) == 4


def test_a_live_pranam_is_received_waiting_or_shown() -> None:
    assert LIVE_PRANAM_STATUSES == {
        PranamStatus.RECEIVED,
        PranamStatus.WAITING,
        PranamStatus.SHOWN,
    }


def test_a_moderator_lists_four_states() -> None:
    assert [s.value for s in ReviewState] == ["waiting", "shown", "declined", "removed"]


def test_no_shape_names_a_person_by_id() -> None:
    models = [
        value
        for value in vars(pranams).values()
        if isinstance(value, type)
        and issubclass(value, BaseModel)
        and value.__module__ == pranams.__name__
    ]
    assert len(models) >= 12
    for model in models:
        for field in model.model_fields:
            assert "user" not in field and "author" not in field, f"{model.__name__}.{field}"


def test_the_elder_shapes_hold_nothing_a_moderator_sees() -> None:
    hidden = {"transcript", "english", "advice", "reason"}
    for model in (PranamTile, MyPranam, PranamAnnouncement, PranamWall, PranamAnnouncementList):
        assert not hidden & set(model.model_fields), model.__name__


def test_a_tile_has_exactly_these_fields() -> None:
    assert set(PranamTile.model_fields) - {"contract_version"} == {
        "id",
        "display_name",
        "seconds",
        "shown_at",
        "words",
        "is_mine",
    }


@pytest.mark.parametrize("seconds", [0, 16])
def test_a_tile_is_one_to_fifteen_seconds(seconds: int) -> None:
    with pytest.raises(ValidationError):
        PranamTile(id="p", display_name="A", seconds=seconds, shown_at=NOW, is_mine=False)


def test_a_review_item_not_checked_by_the_computer_has_no_advice() -> None:
    item = _review()
    assert item.advice is None and item.transcript is None
    checked = _review(
        advice=PranamAdvice(
            label=ModerationLabel.A_DEVOTIONAL, action=ModerationAction.ALLOW, confidence=0.9
        ),
        transcript="నమస్కారం",
        transcript_language="te",
        english="Salutations",
    )
    assert checked.advice.action is ModerationAction.ALLOW


def test_a_transcript_comes_with_its_language() -> None:
    with pytest.raises(ValidationError):
        _review(transcript="hello")
    with pytest.raises(ValidationError):
        _review(transcript_language="te")


@pytest.mark.parametrize(
    ("state", "shown_at"),
    [
        (ReviewState.WAITING, NOW),
        (ReviewState.DECLINED, NOW),
        (ReviewState.SHOWN, None),
        (ReviewState.REMOVED, None),
    ],
)
def test_shown_at_says_whether_it_was_ever_shown(state, shown_at) -> None:
    with pytest.raises(ValidationError):
        _review(state=state, shown_at=shown_at)


def test_words_exist_only_on_a_pranam_that_was_approved() -> None:
    words = PranamWords(text="Salutations", language="en", translated=True)
    with pytest.raises(ValidationError):
        _review(words=words)
    assert _review(state=ReviewState.SHOWN, shown_at=NOW, words=words).words == words


FIXTURES = {
    "pranam_create.json": PranamCreate,
    "pranam_approve.json": PranamApprove,
    "pranam_reason_in.json": PranamReasonIn,
    "pranam_mine.json": MyPranam,
    "pranam_announcement_list.json": PranamAnnouncementList,
    "pranam_wall.json": PranamWall,
    "pranam_review_list.json": PranamReviewList,
    "pranam_review_item.json": PranamReviewItem,
}


@pytest.mark.parametrize("filename,model", FIXTURES.items())
def test_golden_fixture_parses_and_round_trips(filename: str, model: type[BaseModel]) -> None:
    raw = json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))
    assert model.model_validate(raw).model_dump(mode="json") == raw

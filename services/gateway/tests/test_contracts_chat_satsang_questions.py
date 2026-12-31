"""contracts/chat/satsang.py: a listener's question to the speaker (OPEN_QUESTIONS, Week 11 design,
decisions D1-D8).

Golden fixtures (one canonical example each; they fail if a field drifts without a version bump)
and the rules the models enforce on their own.

The tests that matter most are the structural ones, over every `Question*` model in the module, so a
model added later is covered without anyone remembering to: no payload names a person by their
internal id (a question is shown with a DISPLAY NAME), the speaker's shapes can never hold a question
that was held or blocked, and the asker's shapes can never hold the speaker's side of it or the
classifier's reasoning. OPEN_QUESTIONS #25 happened because a read path returned something it held
and "remember to exclude it" failed; these shapes are separate models, so there is nothing to exclude.
"""

import inspect
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from contracts.chat import satsang as satsang_module
from contracts.chat.common import CONTRACTS_VERSION
from contracts.chat.satsang import (
    MAX_QUESTION_AUDIO_MS,
    MAX_QUESTION_TEXT_LENGTH,
    SPEAKER_VISIBLE_STATUSES,
    AskerQuestionStatus,
    QuestionAskerList,
    QuestionAskerOut,
    QuestionCreate,
    QuestionList,
    QuestionOut,
    QuestionStatus,
    SatsangStatus,
    SpeakerQuestionStatus,
    asker_status_of,
)
from pydantic import BaseModel, ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"

MODELS_BY_FIXTURE: dict[str, type[BaseModel]] = {
    "satsang_question_create.json": QuestionCreate,
    "satsang_question_create_text.json": QuestionCreate,
    "satsang_question_out.json": QuestionOut,
    "satsang_question_out_answered.json": QuestionOut,
    "satsang_question_list.json": QuestionList,
    "satsang_question_asker_out.json": QuestionAskerOut,
    "satsang_question_asker_out_not_sent.json": QuestionAskerOut,
    "satsang_question_asker_list.json": QuestionAskerList,
}

# A person is named to the speaker by DISPLAY NAME, never by a row id, on any question shape.
_PERSON_IDS = frozenset(
    {"user_id", "asker_id", "asker_user_id", "author_id", "created_by", "speaker_user_id"}
)
# The speaker's side of a question: not the asker's business.
_SPEAKER_SIDE = frozenset(
    {
        "asker_name",
        "speaker_text",
        "speaker_language",
        "pivot_text_en",
        "original_audio_url",
        "ticket",
        "position",
        "answered_at",
        "source_language",
    }
)
# What the classifier thought, and why: "a precise reason for a block is also a guide to evading the
# classifier" (OPEN_QUESTIONS #18). Never on any question shape.
_CLASSIFIER_REASONING = frozenset(
    {"label", "confidence", "rationale", "model_version", "policy_version", "action"}
)
_AT = datetime(2026, 10, 15, 13, 52, 10, tzinfo=UTC)


def _question_models() -> list[type[BaseModel]]:
    return [
        obj
        for name, obj in inspect.getmembers(satsang_module, inspect.isclass)
        if issubclass(obj, BaseModel)
        and obj.__module__ == satsang_module.__name__
        and name.startswith("Question")
    ]


@pytest.mark.parametrize("filename,model_cls", MODELS_BY_FIXTURE.items())
def test_golden_fixture_parses_and_round_trips(filename, model_cls) -> None:
    raw = json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))
    assert model_cls.model_validate(raw).model_dump(mode="json") == raw
    assert raw["contract_version"] == CONTRACTS_VERSION


def test_every_question_model_is_covered_by_a_fixture() -> None:
    assert {m.__name__ for m in _question_models()} == {
        m.__name__ for m in MODELS_BY_FIXTURE.values()
    }


# --- who may be named, and what each side may be told ------------------------------------------


def test_no_question_shape_names_a_person_by_internal_id() -> None:
    for model in _question_models():
        assert not (_PERSON_IDS & set(model.model_fields)), model.__name__
    assert "asker_name" in QuestionOut.model_fields


def test_the_askers_shapes_hold_none_of_the_speakers_side() -> None:
    for model in (QuestionAskerOut, QuestionAskerList):
        assert not (_SPEAKER_SIDE & set(model.model_fields)), model.__name__


def test_no_question_shape_carries_the_classifiers_reasoning() -> None:
    for model in _question_models():
        assert not (_CLASSIFIER_REASONING & set(model.model_fields)), model.__name__


def test_the_speakers_shapes_hold_no_notice_and_no_asker_status() -> None:
    """The notice is the asker's, written to them in their language; the speaker has no use for it."""
    for model in (QuestionOut, QuestionList):
        assert "notice_text" not in model.model_fields, model.__name__
        assert "notice_language" not in model.model_fields, model.__name__


def test_the_lists_are_typed_to_their_own_side() -> None:
    """Widening one side's shape cannot leak through the other side's list."""
    assert QuestionList.model_fields["items"].annotation == list[QuestionOut]
    assert QuestionAskerList.model_fields["items"].annotation == list[QuestionAskerOut]


# --- the lifecycle (D1) -------------------------------------------------------------------------


def test_the_eight_stored_statuses_are_exactly_these_words() -> None:
    assert {s.value for s in QuestionStatus} == {
        "received",
        "queued",
        "answered",
        "unanswered",
        "held",
        "blocked",
        "failed",
        "withdrawn",
    }


def test_the_speaker_can_only_ever_see_queued_answered_and_unanswered() -> None:
    """Fail-closed moderation (D1), held in the TYPE: a held, blocked, failed or withdrawn question
    cannot be put in a speaker's shape, whatever a route does."""
    assert {s.value for s in SpeakerQuestionStatus} == {"queued", "answered", "unanswered"}
    assert QuestionOut.model_fields["status"].annotation is SpeakerQuestionStatus
    assert {s.value for s in SPEAKER_VISIBLE_STATUSES} == {"queued", "answered", "unanswered"}
    assert all(isinstance(s, QuestionStatus) for s in SPEAKER_VISIBLE_STATUSES)
    for hidden in ("held", "blocked", "failed", "withdrawn", "received"):
        with pytest.raises(ValidationError):
            QuestionOut(**{**_speaker_row(), "status": hidden, "position": None})


def test_the_asker_is_not_told_whether_it_was_held_or_blocked() -> None:
    """D4, reusing #18: a precise reason is a guide to evading the classifier, so held and blocked
    read the same to the person who asked."""
    assert "held" not in {s.value for s in AskerQuestionStatus}
    assert "blocked" not in {s.value for s in AskerQuestionStatus}
    assert asker_status_of(QuestionStatus.HELD) is AskerQuestionStatus.NOT_SENT
    assert asker_status_of(QuestionStatus.BLOCKED) is AskerQuestionStatus.NOT_SENT


def test_every_stored_status_maps_to_one_the_asker_can_be_shown() -> None:
    for status in QuestionStatus:
        assert isinstance(asker_status_of(status), AskerQuestionStatus), status
    assert asker_status_of(QuestionStatus.QUEUED) is AskerQuestionStatus.QUEUED
    assert asker_status_of(QuestionStatus.FAILED) is AskerQuestionStatus.FAILED
    assert asker_status_of(QuestionStatus.WITHDRAWN) is AskerQuestionStatus.WITHDRAWN


# --- asking (QuestionCreate) --------------------------------------------------------------------


def test_a_question_is_either_typed_or_spoken_never_both_and_never_neither() -> None:
    media = {"uri": "media:abc", "format": "webm_opus", "duration_ms": 5000}
    assert QuestionCreate(text="Why?").media_ref is None
    assert QuestionCreate(media_ref=media).text is None
    with pytest.raises(ValidationError, match="exactly one"):
        QuestionCreate()
    with pytest.raises(ValidationError, match="exactly one"):
        QuestionCreate(text="Why?", media_ref=media)


def test_typed_text_is_trimmed_and_may_not_be_blank_or_long() -> None:
    assert QuestionCreate(text="  Why?  ").text == "Why?"
    with pytest.raises(ValidationError):
        QuestionCreate(text="   ")
    assert QuestionCreate(text="a" * MAX_QUESTION_TEXT_LENGTH).text is not None
    with pytest.raises(ValidationError):
        QuestionCreate(text="a" * (MAX_QUESTION_TEXT_LENGTH + 1))
    assert MAX_QUESTION_TEXT_LENGTH == 300


def test_a_declared_duration_over_the_limit_is_refused_and_an_absent_one_is_not() -> None:
    """D6: the declared duration is the client's word, so this refuses only the honest overrun; the
    server's own size limit and the ASR's measured duration are the real checks."""
    base = {"uri": "media:abc", "format": "webm_opus"}
    assert QuestionCreate(media_ref={**base, "duration_ms": MAX_QUESTION_AUDIO_MS}).media_ref
    assert QuestionCreate(media_ref=base).media_ref is not None
    with pytest.raises(ValidationError, match="too long"):
        QuestionCreate(media_ref={**base, "duration_ms": MAX_QUESTION_AUDIO_MS + 1})
    assert MAX_QUESTION_AUDIO_MS == 30_000


@pytest.mark.parametrize("bad", ["", "t", "tele", "TE", "te-IN", "తెలుగు", "e n"])
def test_a_declared_language_is_a_bare_language_code(bad) -> None:
    """The same shape every other language field here has (`LANGUAGE_PATTERN`): two or three
    lowercase letters, no region."""
    with pytest.raises(ValidationError):
        QuestionCreate(text="x", source_lang=bad)


def test_the_declared_language_is_optional() -> None:
    assert QuestionCreate(text="x").source_lang is None
    assert QuestionCreate(text="x", source_lang="te").source_lang == "te"


# --- what the speaker sees (QuestionOut) --------------------------------------------------------


def _speaker_row(**over) -> dict:
    row = {
        "id": "q1",
        "ticket": 1,
        "position": 1,
        "status": SpeakerQuestionStatus.QUEUED,
        "asker_name": "Lakshmi Devi",
        "source_language": "te",
        "speaker_language": "hi",
        "speaker_text": "क्या धैर्य सीखा जा सकता है?",
        "pivot_text_en": "Can patience be learned?",
        "original_audio_url": None,
        "asked_at": _AT,
        "answered_at": None,
    }
    row.update(over)
    return row


def test_a_queued_question_has_a_place_and_an_answered_one_has_an_answer_time() -> None:
    assert QuestionOut(**_speaker_row()).position == 1
    with pytest.raises(ValidationError, match="position"):
        QuestionOut(**_speaker_row(position=None))
    answered = _speaker_row(status=SpeakerQuestionStatus.ANSWERED, position=None, answered_at=_AT)
    assert QuestionOut(**answered).answered_at == _AT
    with pytest.raises(ValidationError, match="position"):
        QuestionOut(**{**answered, "position": 1})
    with pytest.raises(ValidationError, match="answered_at"):
        QuestionOut(**{**answered, "answered_at": None})
    with pytest.raises(ValidationError, match="answered_at"):
        QuestionOut(**_speaker_row(answered_at=_AT))


def test_an_unanswered_question_has_neither_a_place_nor_an_answer_time() -> None:
    row = _speaker_row(status=SpeakerQuestionStatus.UNANSWERED, position=None)
    assert QuestionOut(**row).answered_at is None
    with pytest.raises(ValidationError):
        QuestionOut(**{**row, "position": 2})


def test_a_ticket_and_a_place_start_at_one() -> None:
    for field in ("ticket", "position"):
        with pytest.raises(ValidationError):
            QuestionOut(**_speaker_row(**{field: 0}))


def test_the_speakers_text_may_not_be_blank() -> None:
    with pytest.raises(ValidationError):
        QuestionOut(**_speaker_row(speaker_text=""))


def test_the_queue_says_whether_the_satsang_is_still_on() -> None:
    assert QuestionList(session_status=SatsangStatus.ENDED).items == []
    assert QuestionList.model_fields["session_status"].annotation is SatsangStatus


# --- what the asker sees (QuestionAskerOut) -----------------------------------------------------


def _asker_row(**over) -> dict:
    row = {
        "id": "q1",
        "status": AskerQuestionStatus.QUEUED,
        "asked_at": _AT,
        "questions_ahead": 2,
        "notice_text": None,
        "notice_language": None,
    }
    row.update(over)
    return row


def test_a_count_of_questions_ahead_is_only_for_a_question_still_waiting() -> None:
    assert QuestionAskerOut(**_asker_row()).questions_ahead == 2
    assert QuestionAskerOut(**_asker_row(status=AskerQuestionStatus.RECEIVED)).questions_ahead == 2
    for status in (
        AskerQuestionStatus.ANSWERED,
        AskerQuestionStatus.UNANSWERED,
        AskerQuestionStatus.NOT_SENT,
        AskerQuestionStatus.FAILED,
        AskerQuestionStatus.WITHDRAWN,
    ):
        with pytest.raises(ValidationError, match="questions_ahead"):
            QuestionAskerOut(**_asker_row(status=status))
        assert QuestionAskerOut(**_asker_row(status=status, questions_ahead=None)).status is status
    with pytest.raises(ValidationError):
        QuestionAskerOut(**_asker_row(questions_ahead=-1))


def test_a_notice_comes_with_its_language_and_only_when_nothing_was_sent() -> None:
    sent = _asker_row(
        status=AskerQuestionStatus.NOT_SENT,
        questions_ahead=None,
        notice_text="Your question was not sent to the speaker.",
        notice_language="en",
    )
    assert QuestionAskerOut(**sent).notice_language == "en"
    assert QuestionAskerOut(**{**sent, "status": AskerQuestionStatus.FAILED}).notice_text
    with pytest.raises(ValidationError, match="notice"):
        QuestionAskerOut(**{**sent, "notice_language": None})
    with pytest.raises(ValidationError, match="notice"):
        QuestionAskerOut(**{**sent, "notice_text": None})
    with pytest.raises(ValidationError, match="notice"):
        QuestionAskerOut(**{**sent, "status": AskerQuestionStatus.QUEUED, "questions_ahead": 1})


def test_a_question_that_was_not_sent_may_carry_no_notice_at_all() -> None:
    """The classifier produced none and the translation of one failed: said honestly as absent, not
    filled in with something that was never shown (the same rule as MessageOut.moderation_notice)."""
    row = _asker_row(status=AskerQuestionStatus.NOT_SENT, questions_ahead=None)
    out = QuestionAskerOut(**row)
    assert out.notice_text is None and out.notice_language is None

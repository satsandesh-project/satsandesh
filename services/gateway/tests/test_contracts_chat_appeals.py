"""Appeals contract (contracts/chat/appeals.py): golden fixtures and the shapes the gateway relies on."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from contracts.chat.appeals import (
    QUARANTINE,
    AppealCreate,
    AppealOut,
    AppealResolveIn,
    AppealResolveOut,
)
from pydantic import BaseModel, ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"

MODELS_BY_FIXTURE: dict[str, type[BaseModel]] = {
    "appeal_create.json": AppealCreate,
    "appeal_out.json": AppealOut,
    "appeal_resolve_in.json": AppealResolveIn,
    "appeal_resolve_out.json": AppealResolveOut,
}


@pytest.mark.parametrize("filename,model_cls", MODELS_BY_FIXTURE.items())
def test_golden_fixture_parses_and_round_trips(filename, model_cls) -> None:
    raw = json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))
    assert model_cls.model_validate(raw).model_dump(mode="json") == raw


def test_the_quarantine_is_72_hours() -> None:
    assert QUARANTINE == timedelta(hours=72)


@pytest.mark.parametrize("reason", ["", "x" * 1001])
def test_an_appeal_needs_a_reason_of_reasonable_length(reason) -> None:
    with pytest.raises(ValidationError):
        AppealCreate(reason=reason)


def test_only_two_outcomes_exist() -> None:
    AppealResolveIn(outcome="upheld")
    with pytest.raises(ValidationError):
        AppealResolveIn(outcome="open")


def test_the_senders_view_has_no_moderator_in_it() -> None:
    assert not {"resolved_by", "resolution_note"} & set(AppealOut.model_fields)

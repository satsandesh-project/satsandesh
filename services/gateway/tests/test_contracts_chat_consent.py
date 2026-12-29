"""Consent and "my data" contracts (contracts/chat/consent.py, mydata.py): golden fixtures, and the
shapes the gateway and the clients rely on."""

import json
from pathlib import Path

import pytest
from contracts.chat.admin_org import AdminActionKind
from contracts.chat.consent import (
    CONSENT_TEXT_EN,
    CONSENT_VERSION,
    ConsentAccept,
    ConsentStatusOut,
    ConsentTextOut,
)
from contracts.chat.mydata import (
    ERASED_DISPLAY_NAME,
    ErasureDecideIn,
    ErasureDecideOut,
    ErasureQueueOut,
    ErasureRequestCreate,
    ErasureRequestOut,
    MyDataExport,
)
from pydantic import BaseModel, ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"

MODELS_BY_FIXTURE: dict[str, type[BaseModel]] = {
    "consent_text_out.json": ConsentTextOut,
    "consent_text_out_degraded.json": ConsentTextOut,
    "consent_text_out_english.json": ConsentTextOut,
    "consent_accept.json": ConsentAccept,
    "consent_status_out.json": ConsentStatusOut,
    "consent_status_out_not_yet.json": ConsentStatusOut,
    "erasure_request_create.json": ErasureRequestCreate,
    "erasure_request_out.json": ErasureRequestOut,
    "erasure_request_out_declined.json": ErasureRequestOut,
    "erasure_queue_out.json": ErasureQueueOut,
    "erasure_decide_in.json": ErasureDecideIn,
    "erasure_decide_in_decline.json": ErasureDecideIn,
    "erasure_decide_out.json": ErasureDecideOut,
    "my_data_export.json": MyDataExport,
}


@pytest.mark.parametrize("filename,model_cls", MODELS_BY_FIXTURE.items())
def test_golden_fixture_parses_and_round_trips(filename, model_cls) -> None:
    raw = json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))
    assert model_cls.model_validate(raw).model_dump(mode="json") == raw


def test_the_english_wording_makes_the_proposals_promise_in_plain_words() -> None:
    text = CONSENT_TEXT_EN.lower()
    assert "computer program checks every message" in text  # screened by a program
    assert "moderators" in text  # a person may read it
    assert "private or medical" in text  # do not share
    assert "ask a person at the organisation" in text  # seeing and deleting, until My data opens
    assert 60 <= len(CONSENT_TEXT_EN.split()) <= 120  # quick to hear


def test_the_version_is_a_name_not_a_number_to_compare() -> None:
    assert isinstance(CONSENT_VERSION, str) and CONSENT_VERSION


def test_a_degraded_consent_has_no_voice() -> None:
    with pytest.raises(ValidationError):
        ConsentTextOut(
            version=CONSENT_VERSION,
            language="te",
            in_your_language=True,
            text="x",
            audio_url="/media/abc",
            degraded=True,
        )


def test_an_agreement_says_which_version_in_which_language_and_when() -> None:
    with pytest.raises(ValidationError):
        ConsentStatusOut(current_version=CONSENT_VERSION, accepted=True)
    with pytest.raises(ValidationError):
        ConsentStatusOut(
            current_version=CONSENT_VERSION,
            accepted=False,
            accepted_version=CONSENT_VERSION,
            accepted_language="te",
            accepted_at="2026-12-24T07:30:00Z",
        )


@pytest.mark.parametrize("language", ["", "TE", "telugu", "t"])
def test_accepting_needs_a_language_code(language) -> None:
    with pytest.raises(ValidationError):
        ConsentAccept(version=CONSENT_VERSION, language=language)


def test_nobody_has_to_explain_why_they_want_their_data_erased() -> None:
    assert ErasureRequestCreate().reason is None
    with pytest.raises(ValidationError):
        ErasureRequestCreate(reason="x" * 1001)


def test_there_are_two_decisions_and_nothing_else() -> None:
    ErasureDecideIn(decision="approve")
    ErasureDecideIn(decision="decline", note="why")
    with pytest.raises(ValidationError):
        ErasureDecideIn(decision="delete")


def test_the_erased_name_is_one_fixed_string_and_the_audit_actions_exist() -> None:
    assert ERASED_DISPLAY_NAME == "Removed user"
    assert AdminActionKind("erasure.approve") and AdminActionKind("erasure.decline")


def test_the_export_says_what_it_leaves_out() -> None:
    raw = json.loads((FIXTURES_DIR / "my_data_export.json").read_text(encoding="utf-8"))
    assert raw["notes"], "an export that does not say what is missing reads as complete"
    # No credential of any kind: the export is something a person may hand to a family member.
    flat = json.dumps(raw).lower()
    assert "token" not in flat and "secret" not in flat

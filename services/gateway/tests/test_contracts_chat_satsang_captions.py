"""contracts/chat/satsang.py: the speaker's translated cards (OPEN_QUESTIONS, Week 12 design, W12-1 to W12-9).

Golden fixtures (one canonical example each; they fail if a field drifts without a version bump) and the
rules the models enforce on their own.

The structural tests run over every `Caption*` model in the module, so a model added later is covered
without anyone remembering to: no payload names a person by their internal id, and the LISTENER's shapes can
never hold the poster's side of a card (its status, the English pivot, the other languages, who made it).
The poster's and the listener's shapes are separate models on purpose (OPEN_QUESTIONS #25: "remember to
exclude it" is how a read path leaks).
"""

import inspect
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from contracts.chat import satsang as satsang_module
from contracts.chat.common import CONTRACTS_VERSION
from contracts.chat.satsang import (
    MAX_CAPTION_TEXT_LENGTH,
    CaptionCardCreate,
    CaptionCardOut,
    CaptionCardPosterList,
    CaptionCardPosterOut,
    CaptionCardStatus,
    CaptionCurrentOut,
    CaptionRenderingOut,
    CaptionRenderingStatus,
    SatsangStatus,
)
from pydantic import BaseModel, ValidationError

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "chat"

MODELS_BY_FIXTURE: dict[str, type[BaseModel]] = {
    "satsang_caption_create.json": CaptionCardCreate,
    "satsang_caption_poster_out_ready.json": CaptionCardPosterOut,
    "satsang_caption_poster_out_shown.json": CaptionCardPosterOut,
    "satsang_caption_poster_list.json": CaptionCardPosterList,
    "satsang_caption_card_out.json": CaptionCardOut,
    "satsang_caption_card_out_pending.json": CaptionCardOut,
    "satsang_caption_current.json": CaptionCurrentOut,
    "satsang_caption_current_none.json": CaptionCurrentOut,
}

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


@pytest.mark.parametrize("filename,model_cls", MODELS_BY_FIXTURE.items())
def test_golden_fixture_parses_and_round_trips(filename, model_cls) -> None:
    raw = json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))
    assert model_cls.model_validate(raw).model_dump(mode="json") == raw


def test_the_fixtures_carry_the_current_version() -> None:
    for filename in MODELS_BY_FIXTURE:
        raw = json.loads((FIXTURES_DIR / filename).read_text(encoding="utf-8"))
        assert raw["contract_version"] == CONTRACTS_VERSION, filename


def _caption_models() -> list[type[BaseModel]]:
    return [
        cls
        for name, cls in inspect.getmembers(satsang_module, inspect.isclass)
        if name.startswith("Caption") and issubclass(cls, BaseModel)
    ]


@pytest.mark.parametrize(
    "field", ["created_at", "shown_at", "visible_at", "expires_at", "cleared_at"]
)
def test_a_time_without_a_zone_is_refused_on_a_posters_card(field) -> None:
    """The listener's `posted_at` already insists; a naive time here would be read as local."""
    payload = json.loads(
        (FIXTURES_DIR / "satsang_caption_poster_out_shown.json").read_text("utf-8")
    )
    payload[field] = "2026-12-21T09:00:00"
    with pytest.raises(ValidationError) as refused:
        CaptionCardPosterOut.model_validate(payload)
    assert [(e["loc"], e["type"]) for e in refused.value.errors()] == [((field,), "timezone_aware")]


def test_the_module_has_the_caption_models_this_test_walks() -> None:
    names = {cls.__name__ for cls in _caption_models()}
    assert {
        "CaptionCardCreate",
        "CaptionCardOut",
        "CaptionCardPosterOut",
        "CaptionCardPosterList",
        "CaptionCurrentOut",
        "CaptionRenderingOut",
    } <= names


def test_no_caption_payload_names_a_person_by_id() -> None:
    for cls in _caption_models():
        for field in cls.model_fields:
            assert field == "id" or not (field.endswith("_id") or "user" in field), (cls, field)


def test_the_listeners_card_cannot_hold_the_posters_side() -> None:
    poster_only = {
        "status",
        "pivot_text_en",
        "renderings",
        "source_language",
        "shown_at",
        "cleared_at",
        "created_at",
    }
    assert not poster_only & set(CaptionCardOut.model_fields)
    assert not poster_only & set(CaptionCurrentOut.model_fields)


def test_the_listeners_shapes_hold_the_text_in_their_language_and_when_it_is_visible() -> None:
    fields = set(CaptionCardOut.model_fields)
    assert {
        "id",
        "text",
        "language",
        "visible_in_s",
        "expires_in_s",
        "translation_pending",
    } <= fields


# --- what the poster sends -----------------------------------------------------------------------


def test_a_card_is_trimmed_and_may_name_its_language() -> None:
    card = CaptionCardCreate(text="  Truth alone triumphs.  ", source_language="te")
    assert card.text == "Truth alone triumphs." and card.source_language == "te"
    assert CaptionCardCreate(text="x").source_language is None


@pytest.mark.parametrize("text", ["", "   ", "\n\t"])
def test_an_empty_card_is_refused(text) -> None:
    with pytest.raises(ValidationError):
        CaptionCardCreate(text=text)


def test_the_longest_card_is_accepted_and_one_more_is_not() -> None:
    assert MAX_CAPTION_TEXT_LENGTH == 200
    CaptionCardCreate(text="a" * MAX_CAPTION_TEXT_LENGTH)
    with pytest.raises(ValidationError):
        CaptionCardCreate(text="a" * (MAX_CAPTION_TEXT_LENGTH + 1))


def test_the_length_is_counted_after_trimming() -> None:
    CaptionCardCreate(text="  " + "a" * MAX_CAPTION_TEXT_LENGTH + "  ")


@pytest.mark.parametrize("language", ["TE", "telugu", "t", "te-IN", ""])
def test_a_source_language_is_a_bare_lowercase_subtag(language) -> None:
    with pytest.raises(ValidationError):
        CaptionCardCreate(text="x", source_language=language)


def test_control_characters_are_removed_from_a_card() -> None:
    assert CaptionCardCreate(text="a\x00b\x07c\u200b d").text == "abc d"


# --- the listener's card -------------------------------------------------------------------------


def _card(**changes) -> dict:
    base = {
        "id": "c-1",
        "text": "సత్యమే జయిస్తుంది.",
        "language": "te",
        "in_your_language": True,
        "translation_pending": False,
        "degraded": False,
        "audio_url": "/sessions/s-1/captions/c-1/audio/te",
        "posted_at": NOW,
        "visible_in_s": 0,
        "expires_in_s": 100,
    }
    return base | changes


def test_a_complete_card_is_valid() -> None:
    CaptionCardOut(**_card())


def test_a_card_waiting_for_its_translation_has_no_audio() -> None:
    CaptionCardOut(
        **_card(
            translation_pending=True,
            audio_url=None,
            language="hi",
            text="Truth",
            in_your_language=False,
        )
    )
    with pytest.raises(ValidationError):
        CaptionCardOut(**_card(translation_pending=True))  # audio_url still set


def test_a_degraded_card_is_not_pending_and_has_no_audio() -> None:
    CaptionCardOut(**_card(degraded=True, audio_url=None))
    with pytest.raises(ValidationError):
        CaptionCardOut(**_card(degraded=True, translation_pending=True, audio_url=None))
    with pytest.raises(ValidationError):
        CaptionCardOut(**_card(degraded=True))  # audio_url still set


def test_a_card_not_in_the_listeners_language_has_no_audio() -> None:
    CaptionCardOut(**_card(in_your_language=False, audio_url=None))
    with pytest.raises(ValidationError):
        CaptionCardOut(**_card(in_your_language=False))


@pytest.mark.parametrize("field", ["visible_in_s", "expires_in_s"])
def test_the_seconds_are_never_negative(field) -> None:
    with pytest.raises(ValidationError):
        CaptionCardOut(**_card(**{field: -1}))


def test_the_text_may_not_be_empty() -> None:
    with pytest.raises(ValidationError):
        CaptionCardOut(**_card(text=""))


def test_the_current_card_may_be_none_and_always_says_how_the_satsang_is() -> None:
    out = CaptionCurrentOut(session_status=SatsangStatus.ENDED, card=None)
    assert out.card is None and out.session_status is SatsangStatus.ENDED
    with pytest.raises(ValidationError):
        CaptionCurrentOut(card=None)


# --- the poster's card ---------------------------------------------------------------------------


def _poster(**changes) -> dict:
    base = {
        "id": "c-1",
        "status": CaptionCardStatus.READY,
        "text": "Truth alone triumphs.",
        "source_language": "en",
        "translatable": True,
        "pivot_text_en": "Truth alone triumphs.",
        "renderings": [
            CaptionRenderingOut(
                language="te",
                status=CaptionRenderingStatus.DONE,
                text="x",
                degraded=False,
                has_audio=True,
            ),
        ],
        "created_at": NOW,
        "shown_at": None,
        "visible_at": None,
        "expires_at": None,
        "cleared_at": None,
    }
    return base | changes


def test_a_ready_card_has_not_been_shown() -> None:
    CaptionCardPosterOut(**_poster())
    with pytest.raises(ValidationError):
        CaptionCardPosterOut(**_poster(shown_at=NOW))


def test_a_shown_card_says_when_it_was_shown_when_it_is_visible_and_when_it_expires() -> None:
    shown = _poster(
        status=CaptionCardStatus.SHOWN,
        shown_at=NOW,
        visible_at=NOW + timedelta(seconds=15),
        expires_at=NOW + timedelta(seconds=135),
    )
    CaptionCardPosterOut(**shown)
    for missing in ("shown_at", "visible_at", "expires_at"):
        with pytest.raises(ValidationError):
            CaptionCardPosterOut(**(shown | {missing: None}))


def test_a_card_is_never_visible_before_it_was_shown() -> None:
    with pytest.raises(ValidationError):
        CaptionCardPosterOut(
            **_poster(
                status=CaptionCardStatus.SHOWN,
                shown_at=NOW,
                visible_at=NOW - timedelta(seconds=1),
                expires_at=NOW + timedelta(seconds=100),
            )
        )


def test_a_cleared_card_says_when() -> None:
    CaptionCardPosterOut(**_poster(status=CaptionCardStatus.CLEARED, cleared_at=NOW))
    with pytest.raises(ValidationError):
        CaptionCardPosterOut(**_poster(status=CaptionCardStatus.CLEARED))
    with pytest.raises(ValidationError):
        CaptionCardPosterOut(**_poster(cleared_at=NOW))  # ready, but "cleared_at" set


def test_a_rendering_that_is_done_has_text_and_one_that_is_not_does_not() -> None:
    CaptionRenderingOut(
        language="hi",
        status=CaptionRenderingStatus.PENDING,
        text=None,
        degraded=False,
        has_audio=False,
    )
    with pytest.raises(ValidationError):
        CaptionRenderingOut(
            language="hi",
            status=CaptionRenderingStatus.PENDING,
            text="x",
            degraded=False,
            has_audio=False,
        )
    with pytest.raises(ValidationError):
        CaptionRenderingOut(
            language="hi",
            status=CaptionRenderingStatus.DONE,
            text=None,
            degraded=False,
            has_audio=False,
        )


def test_a_degraded_rendering_has_no_audio() -> None:
    CaptionRenderingOut(
        language="hi", status=CaptionRenderingStatus.DONE, text="x", degraded=True, has_audio=False
    )
    with pytest.raises(ValidationError):
        CaptionRenderingOut(
            language="hi",
            status=CaptionRenderingStatus.DONE,
            text="x",
            degraded=True,
            has_audio=True,
        )


def test_the_list_says_how_the_satsang_is() -> None:
    out = CaptionCardPosterList(session_status=SatsangStatus.LIVE, items=[])
    assert out.items == []

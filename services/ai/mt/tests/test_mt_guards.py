"""
Decoder-loop guards for the MT pivot service. CI-safe: no torch, no model, no network.
The model is a fake that records how generate() is called; the "looping" output is a
synthetic repeated phrase, not any real recording text.
"""

import pytest
import services.ai.mt.app as mt_app
from contracts.ai.language import LanguageCode
from contracts.ai.pivot import PivotResponse
from fastapi.testclient import TestClient
from services.ai.mt.engine import MtEngine, TranslationResult
from services.ai.mt.guards import find_repeated_phrase, max_new_tokens_for
from services.ai.mt.settings import Settings, SettingsError

LOOP = "Hello there, " + "the quick brown fox jumps, " * 6
NORMAL = (
    "Mexico's Early Velasquez finished fifteenth in the men's sitting Super-G. "
    "Adam Hall of New Zealand finished ninth in the men's standing Super-G, "
    "and he said that he was very very happy."
)


# ---- find_repeated_phrase -----------------------------------------------------------


def test_loop_detected_on_synthetic_repeated_phrase() -> None:
    assert find_repeated_phrase(LOOP) == "the quick brown fox jumps"


def test_loop_detected_ignoring_case_and_punctuation() -> None:
    assert find_repeated_phrase("Go on. GO ON! go on, go on") is not None


def test_normal_text_is_not_flagged() -> None:
    assert find_repeated_phrase(NORMAL) is None


def test_ordinary_emphasis_and_two_repeats_are_not_flagged() -> None:
    assert find_repeated_phrase("it was very very good") is None
    assert find_repeated_phrase("come here, come here") is None  # twice is not a loop


def test_empty_text_is_not_flagged() -> None:
    assert find_repeated_phrase("") is None


def test_min_repeats_is_configurable() -> None:
    twice = "come here, come here"
    assert find_repeated_phrase(twice, min_repeats=2) == "come here"


# ---- max_new_tokens_for -------------------------------------------------------------


def test_cap_is_relative_to_input_length() -> None:
    assert max_new_tokens_for(10, 2.0, 16, 256) == 36
    assert max_new_tokens_for(50, 2.0, 16, 256) == 116


def test_cap_never_exceeds_max_length_and_is_at_least_one() -> None:
    assert max_new_tokens_for(1000, 2.0, 16, 256) == 256
    assert max_new_tokens_for(0, 2.0, 0, 256) == 1


# ---- the engine applies the guards (mocked model) -----------------------------------


class _Ids:
    def __init__(self, n: int) -> None:
        self.shape = (1, n)


class _Tokenized(dict):
    def to(self, _device: str) -> "_Tokenized":
        return self


class _FakeTokenizer:
    def __init__(self, n_tokens: int, decoded: str) -> None:
        self._n = n_tokens
        self._decoded = decoded

    def __call__(self, batch, **_kwargs) -> _Tokenized:
        return _Tokenized(input_ids=_Ids(self._n))

    def batch_decode(self, _generated, **_kwargs) -> list[str]:
        return [self._decoded]


class _FakeProcessor:
    def preprocess_batch(self, batch, **_kwargs):
        return batch

    def postprocess_batch(self, decoded, **_kwargs):
        return decoded


class _FakeModel:
    def __init__(self) -> None:
        self.kwargs: dict = {}

    def generate(self, **kwargs):
        self.kwargs = kwargs
        return [[0]]


def _engine(n_tokens: int, decoded: str, **overrides) -> tuple[MtEngine, _FakeModel]:
    engine = MtEngine("m", "cpu", num_beams=5, max_length=256, **overrides)
    model = _FakeModel()
    engine._model = model
    engine._processor = _FakeProcessor()
    engine._tokenizer = _FakeTokenizer(n_tokens, decoded)
    engine._device = "cpu"
    return engine, model


def test_engine_caps_output_relative_to_input_tokens() -> None:
    engine, model = _engine(40, NORMAL)
    engine.translate("x", LanguageCode.TELUGU)
    assert model.kwargs["max_new_tokens"] == 96  # ceil(40 * 2.0) + 16
    assert "max_length" not in model.kwargs
    assert model.kwargs["num_beams"] == 5


def test_engine_cap_respects_max_length() -> None:
    engine, model = _engine(500, NORMAL)
    engine.translate("x", LanguageCode.TELUGU)
    assert model.kwargs["max_new_tokens"] == 256


def test_engine_passes_no_repeat_ngram_size_and_zero_turns_it_off() -> None:
    engine, model = _engine(10, NORMAL, no_repeat_ngram_size=8)
    engine.translate("x", LanguageCode.TELUGU)
    assert model.kwargs["no_repeat_ngram_size"] == 8

    engine, model = _engine(10, NORMAL, no_repeat_ngram_size=0)
    engine.translate("x", LanguageCode.TELUGU)
    assert "no_repeat_ngram_size" not in model.kwargs


def test_engine_flags_loop_output_and_not_normal_output() -> None:
    looping, _ = _engine(10, LOOP)
    assert looping.translate("x", LanguageCode.TELUGU).repeated_phrase is not None
    normal, _ = _engine(10, NORMAL)
    assert normal.translate("x", LanguageCode.TELUGU).repeated_phrase is None


# ---- the app reports it through the existing `degraded` field -----------------------


class _StubLooping:
    model_version = "stub-mt"
    load_duration_ms = 0.0
    warmup_duration_ms = 0.0

    def __init__(self, phrase: str | None) -> None:
        self._phrase = phrase

    def load(self) -> None:
        pass

    def warm_up(self, text: str, source_language) -> None:
        pass

    def translate(self, text: str, source_language) -> TranslationResult:
        return TranslationResult("out", 1.0, 1.0, 1.0, repeated_phrase=self._phrase)


@pytest.mark.parametrize(("phrase", "active"), [("the quick", True), (None, False)])
def test_pivot_reports_repetition_via_degraded(phrase: str | None, active: bool) -> None:
    original = mt_app.engine
    mt_app.engine = _StubLooping(phrase)
    try:
        with TestClient(mt_app.app) as c:
            resp = c.post("/v1/pivot", json={"text": "x", "source_language": "te"})
    finally:
        mt_app.engine = original
    assert resp.status_code == 200
    parsed = PivotResponse.model_validate(resp.json())
    assert parsed.pivot_text == "out"  # the text itself is not altered
    assert parsed.degraded.active is active
    assert (parsed.degraded.detail == "repetition_detected") is active


# ---- settings -----------------------------------------------------------------------


def test_guard_settings_defaults_and_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "MT_MAX_NEW_TOKENS_RATIO",
        "MT_MAX_NEW_TOKENS_MARGIN",
        "MT_NO_REPEAT_NGRAM_SIZE",
        "MT_REPEAT_MIN_REPEATS",
    ):
        monkeypatch.delenv(name, raising=False)
    s = Settings.from_env()
    assert (s.max_new_tokens_ratio, s.max_new_tokens_margin) == (2.0, 16)
    assert (s.no_repeat_ngram_size, s.repeat_min_repeats) == (8, 3)

    monkeypatch.setenv("MT_MAX_NEW_TOKENS_RATIO", "3.5")
    monkeypatch.setenv("MT_NO_REPEAT_NGRAM_SIZE", "0")
    s = Settings.from_env()
    assert s.max_new_tokens_ratio == 3.5
    assert s.no_repeat_ngram_size == 0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MT_MAX_NEW_TOKENS_RATIO", "0.5"),
        ("MT_MAX_NEW_TOKENS_RATIO", "abc"),
        ("MT_MAX_NEW_TOKENS_MARGIN", "-1"),
        ("MT_NO_REPEAT_NGRAM_SIZE", "-2"),
        ("MT_REPEAT_MIN_REPEATS", "1"),
    ],
)
def test_invalid_guard_settings_fail_fast(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(SettingsError):
        Settings.from_env()

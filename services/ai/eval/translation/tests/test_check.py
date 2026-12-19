import re
from pathlib import Path

import pytest
from services.ai.eval.translation import check as ev

RESULTS = Path(__file__).resolve().parents[5] / "infra" / "ai" / "mt_compare" / "results"


def references() -> dict:
    return {s["id"]: {"en": s["en"], "hi": s["hi"]} for s in ev.load_set()["sentences"]}


def test_references_pass_every_check():
    assert ev.check(references()) == []


def test_each_term_is_in_the_telugu_of_the_sentences_that_claim_it():
    data = ev.load_set()
    for sentence in data["sentences"]:
        found = {name for name, term in data["terms"].items() if term["te"] in sentence["te"]}
        assert found == set(sentence["terms"]), sentence["id"]


def test_current_production_output_fails_only_on_satsang_in_hindi():
    outputs = ev.load_outputs([str(RESULTS / "base_mt.json"), str(RESULTS / "base_render.json")])
    assert ev.check(outputs) == [(3, "hi", "lost term: satsang")]


def test_tum_is_reported_and_aap_is_not():
    outputs = references()
    outputs[8]["hi"] = "माँ, क्या तुमने खाना खाया?"
    assert ev.check(outputs) == [(8, "hi", "informal: तुमने")]


def test_a_missing_sentence_fails():
    outputs = references()
    del outputs[2]
    assert ev.check(outputs) == [(2, "en", "no output"), (2, "hi", "no output")]


def test_english_alone_is_not_failed_for_missing_hindi():
    outputs = {i: {"en": row["en"]} for i, row in references().items()}
    assert ev.check(outputs) == []


def test_empty_results_are_an_error_not_a_pass():
    with pytest.raises(ValueError):
        ev.check({})


def test_english_terms_match_whole_words():
    pattern = ev.load_set()["terms"]["prasad"]["en"]
    assert re.search(pattern, "Take prasadam.", re.IGNORECASE)
    assert not re.search(pattern, "Ask Prasadrao.", re.IGNORECASE)

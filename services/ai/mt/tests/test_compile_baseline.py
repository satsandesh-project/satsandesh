"""
Report content from mt/bakeoff/compile_baseline.py. CI-safe: pure function, tiny made-up data.
"""

import importlib.util
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "bakeoff" / "compile_baseline.py"
_spec = importlib.util.spec_from_file_location("compile_baseline", _PATH)
cb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cb)

COMMUNITY_SRC = "COMMUNITY-SOURCE-SECRET"
COMMUNITY_TR = "COMMUNITY-TRANSLATION-SECRET"


def _entry(entry_id, lang, source_type, src, tr):
    return {
        "id": entry_id,
        "source_type": source_type,
        "source_language": lang,
        "source_text": src,
        "translation": tr,
    }


RESULTS = [
    _entry("flores:te-en:0", "te", "flores", "flores src te", "flores tr te"),
    _entry("flores:hi-en:1", "hi", "flores", "flores src hi", "flores tr hi"),
    _entry("community:te:5", "te", "community", COMMUNITY_SRC, COMMUNITY_TR),
    _entry("community:hi:6", "hi", "community", COMMUNITY_SRC, COMMUNITY_TR),
]
RATINGS = {
    "flores:te-en:0": {"rating": 5, "note": "READER-NOTE-NAME-ASHA"},
    "flores:hi-en:1": {"rating": 4, "note": None},
    "community:te:5": {"rating": 2, "note": COMMUNITY_SRC},
    "community:hi:6": {"rating": 3, "note": None},
}


def test_report_states_n_per_pair_and_per_source_type():
    report = cb.build_report(RESULTS, RATINGS)
    assert "| te-en | 2 | 3.50 |" in report
    assert "| hi-en | 2 | 3.50 |" in report
    assert "| flores | 2 | 4.50 |" in report
    assert "| community | 2 | 2.50 |" in report
    assert "Week 6 smoke check" in report


def test_report_states_met_or_missed_against_target():
    report = cb.build_report(RESULTS, RATINGS)
    assert "| flores | 2 | 4.50 | MET |" in report
    assert "| community | 2 | 2.50 | MISSED |" in report
    assert "Overall mean adequacy: 3.50/5 over n=4" in report
    assert "MISSED" in report.split("## FLORES sentences")[0]


def test_report_never_contains_community_text_or_notes():
    report = cb.build_report(RESULTS, RATINGS)
    assert COMMUNITY_SRC not in report
    assert COMMUNITY_TR not in report
    assert "READER-NOTE-NAME-ASHA" not in report
    assert "flores src te" in report  # FLORES is public and is quoted

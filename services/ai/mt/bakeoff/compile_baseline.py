"""
Compiles services/ai/mt/bakeoff/results.json + ratings.json into
docs/MT_BASELINE.md: n and mean adequacy overall, per language pair
(te-en / hi-en) and per source type (FLORES / community), each with a plain
MET / MISSED against the proposal's >= 4.0/5 target.

The document is meant to be committed, so it is deliberately narrow:
  - it says this is the Week 6 smoke check, not the proposal's evaluation;
  - FLORES sentences (public benchmark data) are quoted; community sentences
    and their translations are NEVER quoted -- only counts and aggregate means;
  - free-text rating notes are not reproduced (they could name a person or
    repeat a community sentence), and no reader name exists anywhere in the data.

Run only once real ratings exist (see rate_adequacy.py). This script does
not itself judge anything -- it only aggregates numbers a human already
entered.

Usage:
    cd services/ai
    PYTHONPATH=../.. ./.venv/Scripts/python.exe mt/bakeoff/compile_baseline.py
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

_BAKEOFF_DIR = Path(__file__).resolve().parent
_RESULTS_PATH = _BAKEOFF_DIR / "results.json"
_RATINGS_PATH = _BAKEOFF_DIR / "ratings.json"
_OUT_PATH = Path(__file__).resolve().parents[4] / "docs" / "MT_BASELINE.md"

ADEQUACY_TARGET = 4.0


def _language_pair(source_language: str) -> str:
    return {"te": "te-en", "hi": "hi-en"}.get(source_language, f"{source_language}-en")


_PROPOSAL_EVAL = (
    "the proposal's 50-rendering adequacy sample per language pair (docs/retro/month-1.md, M4)"
)


def verdict(score: float) -> str:
    return "MET" if score >= ADEQUACY_TARGET else "MISSED"


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _group_table(title: str, groups: dict[str, list[int]], keys: list[str]) -> list[str]:
    out = [f"| {title} | n | Mean adequacy | Against {ADEQUACY_TARGET} |", "|---|---|---|---|"]
    for key in keys:
        scores = groups.get(key, [])
        if scores:
            out.append(f"| {key} | {len(scores)} | {mean(scores):.2f} | {verdict(mean(scores))} |")
        else:
            out.append(f"| {key} | 0 | - | - |")
    return out


def build_report(results: list[dict], ratings: dict, now: datetime | None = None) -> str:
    """Pure function: results.json + ratings.json contents in, Markdown out."""
    by_id = {r["id"]: r for r in results}
    rated = []
    for entry_id, rating in ratings.items():
        if entry_id not in by_id:
            continue
        result = by_id[entry_id]
        rated.append(
            {
                **result,
                "language_pair": _language_pair(result["source_language"]),
                "rating": rating["rating"],
            }
        )
    if not rated:
        raise ValueError("no rated entries")

    stamp = (now or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M UTC")
    overall = mean(r["rating"] for r in rated)
    by_pair: dict[str, list[int]] = {}
    by_type: dict[str, list[int]] = {}
    by_both: dict[str, list[int]] = {}
    for r in rated:
        by_pair.setdefault(r["language_pair"], []).append(r["rating"])
        by_type.setdefault(r["source_type"], []).append(r["rating"])
        by_both.setdefault(f"{r['language_pair']} / {r['source_type']}", []).append(r["rating"])
    unrated = len([r for r in results if r["id"] not in ratings])

    pairs = sorted({_language_pair(r["source_language"]) for r in results} | set(by_pair))
    types = ["flores", "community"]
    both = [f"{p} / {t}" for p in pairs for t in types]

    out = [
        "# MT pivot adequacy baseline (Week 6 smoke check)",
        "",
        (
            f"Generated {stamp} by `services/ai/mt/bakeoff/compile_baseline.py` from human "
            "adequacy ratings (1-5). The ratings and the raw results are local-only files "
            "(`ratings.json`, `results.json`, both gitignored); this document is the only part "
            "meant to be shared. No reader name is recorded anywhere in that data."
        ),
        "",
        "## What this is, and is not",
        "",
        (
            f"This is the **Week 6 smoke check**: about 20 to 30 sentences ({len(rated)} rated "
            f"here), enough to catch a broken pivot. It is **not** {_PROPOSAL_EVAL}. "
            "A pass here does not mean the proposal's target is met at that sample size."
        ),
        "",
        "## Result",
        "",
        (
            f"**Overall mean adequacy: {overall:.2f}/5 over n={len(rated)}. Target "
            f">= {ADEQUACY_TARGET}/5: {verdict(overall)}.**"
        ),
        "",
    ]
    if unrated:
        out += [
            (
                f"{unrated} entr{'y' if unrated == 1 else 'ies'} in results.json had no rating "
                "and are not counted."
            ),
            "",
        ]
    out += _group_table("Language pair", by_pair, pairs) + [""]
    out += _group_table("Source type", by_type, types) + [""]
    out += _group_table("Language pair / source type", by_both, both) + [""]
    out += [
        (
            "Community-sourced sentences (real, informal, human-provided) appear in this document "
            "only as the counts and means above, never as text. A group with a small n is close "
            "to a single person's single rating; read it as a signal, not a measurement."
        ),
        "",
        "## FLORES sentences",
        "",
        (
            "FLORES-200 devtest is a public benchmark (CC-BY-SA 4.0), so these are quoted. "
            "Rating notes are not reproduced."
        ),
        "",
        "| id | language pair | source | translation | rating |",
        "|---|---|---|---|---|",
    ]
    for r in rated:
        if r["source_type"] != "flores":
            continue
        out.append(
            f"| {r['id']} | {r['language_pair']} | {_cell(r['source_text'])} | "
            f"{_cell(r['translation'])} | {r['rating']} |"
        )
    out.append("")
    return "\n".join(out) + "\n"


def main() -> None:
    if not _RESULTS_PATH.is_file():
        print(f"{_RESULTS_PATH} does not exist -- run run_batch.py first.")
        raise SystemExit(1)
    if not _RATINGS_PATH.is_file():
        print(f"{_RATINGS_PATH} does not exist -- run rate_adequacy.py first.")
        raise SystemExit(1)

    results = json.loads(_RESULTS_PATH.read_text(encoding="utf-8"))
    ratings = json.loads(_RATINGS_PATH.read_text(encoding="utf-8"))
    try:
        report = build_report(results, ratings)
    except ValueError:
        print("No rated entries found -- nothing to compile.")
        raise SystemExit(1) from None

    _OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    _OUT_PATH.write_text(report, encoding="utf-8")
    known = {r["id"] for r in results}
    print(f"Wrote {_OUT_PATH} ({sum(1 for k in ratings if k in known)} rated entries).")


if __name__ == "__main__":
    main()

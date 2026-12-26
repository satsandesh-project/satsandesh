"""
Interactive 1-5 adequacy rating CLI for services/ai/mt/bakeoff/results.json.

This tool does not judge translation quality itself -- every rating comes
from a real person typing a number, because adequacy is a bilingual-fluency
judgment call, not something to simulate.

Usage:
    cd services/ai
    PYTHONPATH=../.. ./.venv/Scripts/python.exe mt/bakeoff/rate_adequacy.py
    PYTHONPATH=../.. ./.venv/Scripts/python.exe mt/bakeoff/rate_adequacy.py --redo flores:te-en:0

A reader who is not comfortable in a terminal can use a spreadsheet instead:
    rate_adequacy.py --export-sheet sheet.csv     # writes the un-rated entries
    (open sheet.csv in Excel/Sheets, type 1-5 in the rating column, save as CSV)
    rate_adequacy.py --import-sheet sheet.csv     # validates and merges into ratings.json
The sheet holds real sentences, so it must live OUTSIDE the git checkout; both
commands refuse a path inside it. No name column exists and none is recorded.

Ratings are saved to ratings.json immediately after each entry, so quitting
partway through (Ctrl+C or typing 'q' at the rating prompt) never loses
already-saved progress.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

_BAKEOFF_DIR = Path(__file__).resolve().parent
_RESULTS_PATH = _BAKEOFF_DIR / "results.json"
_RATINGS_PATH = _BAKEOFF_DIR / "ratings.json"
_REPO_ROOT = Path(__file__).resolve().parents[4]

SHEET_COLUMNS = ["id", "language_pair", "source_text", "translation", "rating"]


class SheetError(Exception):
    """The sheet cannot be merged; `problems` lists every reason (all-or-nothing)."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def load_results() -> list[dict]:
    if not _RESULTS_PATH.is_file():
        print(f"{_RESULTS_PATH} does not exist -- run run_batch.py first.")
        raise SystemExit(1)
    return json.loads(_RESULTS_PATH.read_text(encoding="utf-8"))


def load_ratings() -> dict:
    if not _RATINGS_PATH.is_file():
        return {}
    return json.loads(_RATINGS_PATH.read_text(encoding="utf-8"))


def save_ratings(ratings: dict) -> None:
    _RATINGS_PATH.write_text(json.dumps(ratings, ensure_ascii=False, indent=2), encoding="utf-8")


def language_pair(source_language: str) -> str:
    return f"{source_language}-en"


def _refuse_inside_repo(path: Path) -> None:
    resolved = path.resolve()
    if resolved == _REPO_ROOT or _REPO_ROOT in resolved.parents:
        raise SheetError(
            [
                (
                    f"{path} is inside the git checkout. The sheet holds real sentences; "
                    "put it outside the repo (e.g. your Documents folder)."
                )
            ]
        )


def export_sheet(results: list[dict], ratings: dict, path: Path) -> int:
    """Write the not-yet-rated entries to a CSV (UTF-8 with BOM so Excel shows Telugu and
    Hindi correctly). The rating column is empty. Returns the number of rows written."""
    _refuse_inside_repo(path)
    rows = [r for r in results if r["id"] not in ratings]
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(SHEET_COLUMNS)
        for r in rows:
            writer.writerow(
                [
                    r["id"],
                    language_pair(r["source_language"]),
                    r["source_text"],
                    r["translation"],
                    "",
                ]
            )
    return len(rows)


def read_sheet_ratings(path: Path, results: list[dict]) -> dict[str, int]:
    """Parse and validate a filled-in sheet. Raises SheetError listing every problem; a blank
    rating, a non-integer, a value outside 1-5, an unknown or duplicate id are all errors,
    never silently skipped."""
    _refuse_inside_repo(path)
    known = {r["id"] for r in results}
    problems: list[str] = []
    found: dict[str, int] = {}
    seen: set[str] = set()
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in ("id", "rating") if c not in (reader.fieldnames or [])]
        if missing:
            raise SheetError([f"sheet is missing column(s): {', '.join(missing)}"])
        for line_no, row in enumerate(reader, start=2):  # line 1 is the header
            entry_id = (row.get("id") or "").strip()
            raw = (row.get("rating") or "").strip()
            if not entry_id:
                problems.append(f"line {line_no}: empty id")
                continue
            if entry_id not in known:
                problems.append(f"line {line_no}: id {entry_id!r} is not in results.json")
                continue
            if entry_id in seen:
                problems.append(f"line {line_no}: duplicate id {entry_id!r}")
                continue
            seen.add(entry_id)
            if not raw:
                problems.append(f"line {line_no}: {entry_id}: rating is blank")
                continue
            if not (raw.isascii() and raw.isdigit()) or not (1 <= int(raw) <= 5):
                problems.append(f"line {line_no}: {entry_id}: rating {raw!r} is not an integer 1-5")
                continue
            found[entry_id] = int(raw)
    if not found and not problems:
        problems.append("sheet has no rows")
    if problems:
        raise SheetError(problems)
    return found


def merge_sheet_ratings(ratings: dict, sheet: dict[str, int]) -> tuple[dict, int, int]:
    """Merge into a copy of `ratings`; keeps any existing note. Returns (merged, added, changed)."""
    merged = {k: dict(v) for k, v in ratings.items()}
    added = changed = 0
    for entry_id, value in sheet.items():
        if entry_id in merged:
            if merged[entry_id].get("rating") != value:
                changed += 1
            merged[entry_id]["rating"] = value
        else:
            merged[entry_id] = {"rating": value, "note": None}
            added += 1
    return merged, added, changed


def prompt_rating(entry_id: str) -> int | None:
    """Returns an int 1-5, or None if the user typed 'q' to quit."""
    while True:
        raw = input(f"Adequacy rating for {entry_id} (1-5, or 'q' to quit): ").strip()
        if raw.lower() == "q":
            return None
        try:
            value = int(raw)
        except ValueError:
            print("  Not a number -- enter an integer 1-5, or 'q' to quit.")
            continue
        if not (1 <= value <= 5):
            print("  Out of range -- enter an integer 1-5, or 'q' to quit.")
            continue
        return value


def rate_entry(entry: dict) -> dict | None:
    print()
    print(f"--- {entry['id']} ({entry['source_type']}, {entry['source_language']}) ---")
    print(f"Source:      {entry['source_text']}")
    if entry.get("reference_text"):
        print(f"FLORES ref:  {entry['reference_text']}  (context only, not a required match)")
    print(f"Translation: {entry['translation']}")

    rating = prompt_rating(entry["id"])
    if rating is None:
        return None

    note = input("Optional note (Enter to skip): ").strip()
    return {"rating": rating, "note": note or None}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--redo",
        metavar="ID",
        help="re-rate a specific entry id even if it already has a saved rating",
    )
    sheet = parser.add_mutually_exclusive_group()
    sheet.add_argument(
        "--export-sheet",
        metavar="FILE",
        help="write the un-rated entries to a CSV (id, language pair, source, translation, "
        "empty rating) for rating in a spreadsheet; FILE must be outside the git checkout",
    )
    sheet.add_argument(
        "--import-sheet",
        metavar="FILE",
        help="read ratings back from a CSV made by --export-sheet; validates every row "
        "(integer 1-5, no blanks) and merges into ratings.json, all-or-nothing",
    )
    args = parser.parse_args()

    results = load_results()
    ratings = load_ratings()

    if args.export_sheet or args.import_sheet:
        try:
            if args.export_sheet:
                n = export_sheet(results, ratings, Path(args.export_sheet))
                print(f"Wrote {n} un-rated entries to {args.export_sheet} (rating column empty).")
            else:
                merged, added, changed = merge_sheet_ratings(
                    ratings, read_sheet_ratings(Path(args.import_sheet), results)
                )
                save_ratings(merged)
                print(
                    f"Imported {added + changed} rating(s): {added} new, {changed} changed. "
                    f"{len(merged)}/{len(results)} entries rated. Saved to {_RATINGS_PATH}."
                )
        except SheetError as exc:
            print("Nothing was saved:")
            for problem in exc.problems:
                print(f"  - {problem}")
            raise SystemExit(1) from exc
        return

    if args.redo:
        matches = [r for r in results if r["id"] == args.redo]
        if not matches:
            print(f"No result with id {args.redo!r} found in {_RESULTS_PATH}.")
            raise SystemExit(1)
        outcome = rate_entry(matches[0])
        if outcome is not None:
            ratings[args.redo] = outcome
            save_ratings(ratings)
            print(f"Saved rating for {args.redo}.")
        else:
            print("Quit without saving.")
        return

    to_rate = [r for r in results if r["id"] not in ratings]
    skipped = len(results) - len(to_rate)
    if skipped:
        print(
            f"Skipping {skipped} entr{'y' if skipped == 1 else 'ies'} already rated "
            f"(use --redo <id> to re-rate one specifically)."
        )
    if not to_rate:
        print("Nothing left to rate.")
        return

    print(f"{len(to_rate)} entries left to rate. Type 'q' at any prompt to stop and save progress.")

    try:
        for entry in to_rate:
            outcome = rate_entry(entry)
            if outcome is None:
                print("\nStopped. Progress so far is already saved.")
                break
            ratings[entry["id"]] = outcome
            save_ratings(ratings)
    except KeyboardInterrupt:
        print("\nInterrupted. Progress so far is already saved.")
        sys.exit(130)

    print(f"\n{len(ratings)}/{len(results)} entries rated so far. Saved to {_RATINGS_PATH}.")


if __name__ == "__main__":
    main()

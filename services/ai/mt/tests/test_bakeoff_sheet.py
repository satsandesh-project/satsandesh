"""
Sheet export/import in mt/bakeoff/rate_adequacy.py. CI-safe: no model, no network.
Sentences are synthetic placeholders; files live under pytest's tmp_path (outside the repo).
"""

import csv
import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "bakeoff" / "rate_adequacy.py"
_spec = importlib.util.spec_from_file_location("rate_adequacy", _PATH)
ra = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ra)

RESULTS = [
    {
        "id": "flores:te-en:0",
        "source_language": "te",
        "source_text": "src one",
        "translation": "tr one",
    },
    {
        "id": "flores:hi-en:1",
        "source_language": "hi",
        "source_text": "src two",
        "translation": "tr two",
    },
]


def _write_sheet(path: Path, ratings: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(ra.SHEET_COLUMNS)
        for row, rating in zip(RESULTS, ratings, strict=True):
            writer.writerow([row["id"], "x", row["source_text"], row["translation"], rating])


def test_export_writes_header_and_empty_rating_column(tmp_path):
    path = tmp_path / "sheet.csv"
    assert ra.export_sheet(RESULTS, {}, path) == 2
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == ["id", "language_pair", "source_text", "translation", "rating"]
    assert rows[1] == ["flores:te-en:0", "te-en", "src one", "tr one", ""]
    assert rows[2][-1] == ""


def test_import_accepts_integers_1_to_5(tmp_path):
    path = tmp_path / "sheet.csv"
    _write_sheet(path, ["1", "5"])
    assert ra.read_sheet_ratings(path, RESULTS) == {"flores:te-en:0": 1, "flores:hi-en:1": 5}


@pytest.mark.parametrize("bad", ["", "0", "6", "4.5", "abc", "-1"])
def test_import_rejects_blank_out_of_range_and_non_integer(tmp_path, bad):
    path = tmp_path / "sheet.csv"
    _write_sheet(path, ["3", bad])
    with pytest.raises(ra.SheetError):
        ra.read_sheet_ratings(path, RESULTS)

"""Mechanical checks on translator output for the sentences in set.json.

    python -m services.ai.eval.translation.check RESULTS.json [MORE.json ...]

A results file is what infra/ai/mt_compare writes: a list of {"id", "en"?, "hi"?}, or
{"rows": [...]}. Several files are merged by id, so English and Hindi may come separately.
Exit status 1 if any check fails. Passing does not mean the translation is good.
"""

import json
import re
import sys
from pathlib import Path

SET_PATH = Path(__file__).with_name("set.json")

# Hindi words that address the reader as tu/tum. Elders are addressed as aap.
INFORMAL_HINDI = frozenset(
    "तू तूने तेरा तेरी तेरे तुझे तुझको तुम तुमने तुमको तुमसे तुम्हें तुम्हे तुम्हारा तुम्हारी तुम्हारे".split()  # noqa: SIM905
)
# Splits on anything outside Devanagari, and on the danda, so vowel signs stay in their word.
NOT_DEVANAGARI = re.compile(r"[^\u0900-\u0963\u0971-\u097F]+")


def load_set() -> dict:
    return json.loads(SET_PATH.read_text(encoding="utf-8"))


def load_outputs(paths: list[str]) -> dict[int, dict[str, str]]:
    outputs: dict[int, dict[str, str]] = {}
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for row in data["rows"] if isinstance(data, dict) else data:
            merged = outputs.setdefault(row["id"], {})
            merged.update({lang: row[lang] for lang in ("en", "hi") if lang in row})
    return outputs


def check(outputs: dict[int, dict[str, str]]) -> list[tuple[int, str, str]]:
    """Return (sentence id, language, problem) for every failed check.

    A language is checked only if at least one row has it; then every sentence needs it.
    """
    data = load_set()
    languages = [lang for lang in ("en", "hi") if any(lang in row for row in outputs.values())]
    if not languages:
        raise ValueError("no 'en' or 'hi' output in the results")
    failures = []
    for sentence in data["sentences"]:
        for lang in languages:
            text = outputs.get(sentence["id"], {}).get(lang, "").strip()
            if not text:
                failures.append((sentence["id"], lang, "no output"))
                continue
            for term in sentence["terms"]:
                if not re.search(data["terms"][term][lang], text, re.IGNORECASE):
                    failures.append((sentence["id"], lang, f"lost term: {term}"))
            if lang == "hi":
                informal = sorted(INFORMAL_HINDI.intersection(NOT_DEVANAGARI.split(text)))
                if informal:
                    failures.append((sentence["id"], lang, "informal: " + " ".join(informal)))
    return failures


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    failures = check(load_outputs(argv))
    for sentence_id, lang, problem in failures:
        print(f"#{sentence_id} {lang}: {problem}")
    print(f"{len(failures)} failed check(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))

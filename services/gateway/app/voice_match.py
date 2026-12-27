"""Finding a person from a spoken name: the same name can arrive as "Lakshmi", "Laxmi",
"లక్ష్మి" or "लक्ष्मी", so everything is brought to one rough Latin sound-spelling first.

`sound(text)` turns a name in Latin, Telugu or Devanagari script into that spelling: aspirates
and long vowels are folded (kh -> k, ee -> i), `x` is `ks`, `w` is `v`, doubled letters are
single. Two forms are compared, the full sound-spelling and its consonants alone, because a
speech engine loses vowels more often than consonants. Neither is a phonetic dictionary; it is a
small table that gets the common Indian names right and fails soft (a poor score, never a crash).

`match(spoken, contacts)` scores each contact's whole name and each of its words against what was
said, and answers `Match(people, ambiguous)`:

- one person clearly best -> that person;
- a whole-name match beats words that merely share a name ("Lakshmi" is the contact called
  Lakshmi, not Lakshmi Rao);
- several about equally good -> all of them, so the person is asked which one;
- none good enough -> nobody.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

THRESHOLD = 0.72  # below this a name is "not found"
TIE_MARGIN = 0.08  # within this of the best, two names are "both"
WHOLE_NAME = 0.95  # a whole-name score this high settles it

# Devanagari and Telugu: consonant -> Latin sound; the inherent vowel is added after it.
_CONSONANTS = {
    "क": "k", "ख": "k", "ग": "g", "घ": "g", "ङ": "n", "च": "c", "छ": "c", "ज": "j", "झ": "j",
    "ञ": "n", "ट": "t", "ठ": "t", "ड": "d", "ढ": "d", "ण": "n", "त": "t", "थ": "t", "द": "d",
    "ध": "d", "न": "n", "प": "p", "फ": "p", "ब": "b", "भ": "b", "म": "m", "य": "y", "र": "r",
    "ल": "l", "ळ": "l", "व": "v", "श": "s", "ष": "s", "स": "s", "ह": "h", "ड़": "d", "ढ़": "d",
    "క": "k", "ఖ": "k", "గ": "g", "ఘ": "g", "ఙ": "n", "చ": "c", "ఛ": "c", "జ": "j", "ఝ": "j",
    "ఞ": "n", "ట": "t", "ఠ": "t", "డ": "d", "ఢ": "d", "ణ": "n", "త": "t", "థ": "t", "ద": "d",
    "ధ": "d", "న": "n", "ప": "p", "ఫ": "p", "బ": "b", "భ": "b", "మ": "m", "య": "y", "ర": "r",
    "ఱ": "r", "ల": "l", "ళ": "l", "వ": "v", "శ": "s", "ష": "s", "స": "s", "హ": "h",
}  # fmt: skip
_VOWEL_SIGNS = {
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o",
    "ौ": "au", "ॅ": "e", "ॉ": "o",
    "ా": "a", "ి": "i", "ీ": "i", "ు": "u", "ూ": "u", "ృ": "ri", "ె": "e", "ే": "e", "ై": "ai",
    "ొ": "o", "ో": "o", "ౌ": "au",
}  # fmt: skip
_VOWELS = {
    "अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri", "ए": "e", "ऐ": "ai",
    "ओ": "o", "औ": "au",
    "అ": "a", "ఆ": "a", "ఇ": "i", "ఈ": "i", "ఉ": "u", "ఊ": "u", "ఋ": "ri", "ఎ": "e", "ఏ": "e",
    "ఐ": "ai", "ఒ": "o", "ఓ": "o", "ఔ": "au",
}  # fmt: skip
_VIRAMAS = {"्", "్"}
_NASALS = {"ं": "n", "ँ": "n", "ం": "n", "ఁ": "n"}
_VISARGAS = {"ः", "ః"}
_NUKTA = "़"

# Latin: longest first, so "ksh" is taken before "k" + "sh".
_LATIN_RULES = [
    ("ksh", "ks"), ("chh", "c"), ("sch", "sk"), ("kh", "k"), ("gh", "g"), ("ch", "c"),
    ("th", "t"), ("dh", "d"), ("bh", "b"), ("ph", "p"), ("sh", "s"), ("jh", "j"), ("ck", "k"),
    ("ee", "i"), ("oo", "u"), ("aa", "a"), ("ii", "i"), ("uu", "u"), ("x", "ks"), ("w", "v"),
    ("z", "j"), ("q", "k"), ("f", "p"), ("c", "k"), ("ay", "ai"),
]  # fmt: skip


def _indic(text: str) -> str:
    out: list[str] = []
    chars = list(text)
    for index, ch in enumerate(chars):
        nxt = chars[index + 1] if index + 1 < len(chars) else ""
        if ch in _CONSONANTS:
            out.append(_CONSONANTS[ch])
            joined = nxt in _VIRAMAS or nxt in _VOWEL_SIGNS
            if nxt == _NUKTA:
                joined = (chars[index + 2] if index + 2 < len(chars) else "") in _VIRAMAS
            word_end = not nxt or not _is_indic(nxt)
            telugu = "\u0c00" <= ch <= "\u0c7f"
            if not joined and (not word_end or telugu):
                # The inherent vowel. Hindi drops it at the end of a word (Ram, not Rama); Telugu
                # keeps it (Seeta, Krishna).
                out.append("a")
        elif ch in _VOWEL_SIGNS:
            out.append(_VOWEL_SIGNS[ch])
        elif ch in _VOWELS:
            out.append(_VOWELS[ch])
        elif ch in _NASALS:
            out.append("n")
        elif ch in _VISARGAS:
            out.append("h")
        elif ch in _VIRAMAS or ch == _NUKTA or ch in "\u200c\u200d":
            continue
        else:
            out.append(ch)
    return "".join(out)


def _is_indic(ch: str) -> bool:
    return "\u0900" <= ch <= "\u097f" or "\u0c00" <= ch <= "\u0c7f"


def sound(text: str) -> str:
    """A name as a rough Latin sound-spelling (see the module docstring)."""
    text = unicodedata.normalize("NFC", text).casefold()
    text = "".join(ch if ch.isalpha() or ch.isspace() or _is_mark(ch) else " " for ch in text)
    text = _indic(text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    for latin, folded in _LATIN_RULES:
        text = text.replace(latin, folded)
    text = re.sub(r"(.)\1+", r"\1", text)  # doubled letters
    text = re.sub(r"[^a-z\s]", "", text)
    return " ".join(text.split())


def _is_mark(ch: str) -> bool:
    return unicodedata.category(ch).startswith("M")


def consonants(spelling: str) -> str:
    return re.sub(r"[aeiou]", "", spelling)


def _distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


def similarity(a: str, b: str) -> float:
    """0..1 between two names, by sound. 1.0 for names that sound-spell the same."""
    sa, sb = sound(a), sound(b)
    if not sa or not sb:
        return 0.0
    full = 1 - _distance(sa, sb) / max(len(sa), len(sb))
    ca, cb = consonants(sa), consonants(sb)
    skeleton = 1 - _distance(ca, cb) / max(len(ca), len(cb)) if ca and cb else 0.0
    return 0.5 * full + 0.5 * skeleton


@dataclass(frozen=True)
class Candidate:
    contact_id: str
    name: str
    score: float
    whole: bool  # the whole saved name matched, not just one word of it


@dataclass(frozen=True)
class Match:
    people: list[Candidate]  # empty: nobody; one: that person; several: ask which

    @property
    def ambiguous(self) -> bool:
        return len(self.people) > 1


def _score(spoken: str, name: str) -> tuple[float, bool]:
    whole = similarity(spoken, name)
    words = name.split()
    spoken_count = len(spoken.split())
    # every run of as many words as were spoken ("Lakshmi" against "Aunt Lakshmi Rao")
    parts = [
        similarity(spoken, " ".join(words[i : i + spoken_count]))
        for i in range(max(1, len(words) - spoken_count + 1))
    ]
    best_part = max(parts, default=0.0)
    return (whole, True) if whole >= best_part else (best_part, False)


def match(spoken: str, contacts: list[tuple[str, str]], *, limit: int = 5) -> Match:
    """`contacts` is (id, name). See the module docstring for the rules."""
    scored: list[Candidate] = []
    seen: set[str] = set()
    for contact_id, name in contacts:
        if contact_id in seen or not name.strip():
            continue
        seen.add(contact_id)
        score, whole = _score(spoken, name)
        if score >= THRESHOLD:
            scored.append(Candidate(contact_id, name, score, whole))
    if not scored:
        return Match([])
    scored.sort(key=lambda c: (-c.score, c.name))
    exact = [c for c in scored if c.whole and c.score >= WHOLE_NAME]
    if len(exact) == 1 and all(
        not c.whole or c is exact[0] for c in scored if c.score >= WHOLE_NAME
    ):
        return Match(exact)
    best = scored[0].score
    close = [c for c in scored if best - c.score <= TIE_MARGIN]
    return Match(close[:limit])

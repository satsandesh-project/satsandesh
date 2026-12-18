"""
Decoder-loop guards for the MT pivot service (pure functions: no torch, no model).

A garbled ASR transcript can send IndicTrans2 into a decoder loop: one phrase repeated
until the generation cap. Two guards, see services/ai/DECISIONS.md:

  * max_new_tokens_for  -- cap the output length relative to the input length, so a loop
    costs at most a bounded number of decode steps instead of the full max_length.
  * find_repeated_phrase -- post-check on the decoded text; the service reports a hit
    through the existing `degraded` field (no contract change).
"""

from __future__ import annotations

import math
import re

_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.UNICODE)
MAX_PHRASE_WORDS = 8


def max_new_tokens_for(input_tokens: int, ratio: float, margin: int, max_length: int) -> int:
    """Output cap: ratio x input tokens + margin, never above max_length, at least 1."""
    return max(1, min(max_length, math.ceil(input_tokens * ratio) + margin))


def find_repeated_phrase(text: str, min_repeats: int = 3) -> str | None:
    """The first phrase (1..MAX_PHRASE_WORDS words, case-insensitive, punctuation ignored)
    that occurs `min_repeats` or more times back to back; None when there is none.
    A single word needs one more repeat than a longer phrase so ordinary emphasis
    ("very very good") is not flagged."""
    words = [w.lower() for w in _WORD.findall(text)]
    for n in range(1, MAX_PHRASE_WORDS + 1):
        needed = min_repeats + 1 if n == 1 else min_repeats
        for start in range(len(words) - n * needed + 1):
            gram = words[start : start + n]
            reps = 1
            pos = start + n
            while words[pos : pos + n] == gram:
                reps += 1
                pos += n
            if reps >= needed:
                return " ".join(gram)
    return None

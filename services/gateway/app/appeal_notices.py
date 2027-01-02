"""What a sender is told when a moderator has answered their appeal (contracts/chat/appeals.py).

PLACEHOLDER WORDING. What a sender is told is the moderation lane's to write (M4), and a native
Telugu and Hindi reader's to check; these are short, plain and kind, and nothing more. One place, so
changing the words is one edit. A language with no entry gets English.
"""

from __future__ import annotations

DEFAULT_LANGUAGE = "en"

OUTCOME_NOTICES: dict[str, dict[str, str]] = {
    "overturned": {
        "te": "సమీక్ష తర్వాత మీ సందేశం పంపబడింది.",
        "hi": "समीक्षा के बाद आपका संदेश भेज दिया गया।",
        "en": "After review, your message was sent.",
    },
    "upheld": {
        "te": "సమీక్ష తర్వాత కూడా ఈ సందేశం పంపబడదు.",
        "hi": "समीक्षा के बाद भी यह संदेश नहीं भेजा जाएगा।",
        "en": "After review, this message will not be sent.",
    },
}


def outcome_notice(outcome: str, language: str) -> tuple[str, str]:
    """`(text, language)` for an outcome (`upheld` or `overturned`) in the sender's language."""
    texts = OUTCOME_NOTICES[outcome]
    chosen = language if language in texts else DEFAULT_LANGUAGE
    return texts[chosen], chosen

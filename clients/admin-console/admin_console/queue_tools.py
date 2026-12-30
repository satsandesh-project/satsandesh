"""Filtering the review queue and saying how long things have waited. No screen here.

The queue is already all of it (the source follows the gateway's pages to the end), so
filtering here hides nothing the server has not sent.
"""

from __future__ import annotations

from admin_console.health_tiles import duration

ANY = "any"
DEGRADED = "degraded"  # held because the model gave no answer
REASONS = [
    (ANY, "Any reason"),
    ("A_DEVOTIONAL", "Devotional"),
    ("B_ORGANIZATIONAL", "Organisation news"),
    ("C_PERSONAL", "Personal or off-topic"),
    ("D_DISPUTATIONAL", "Argument or dispute"),
    ("E_HARMFUL", "Harmful or unsafe"),
    (DEGRADED, "No model verdict"),
]
WHERE = [(ANY, "Circles and people"), ("circle", "To a circle"), ("user", "To one person")]


def matching(rows: list, reason: str, language: str, where: str) -> list:
    def keep(row) -> bool:
        if reason == DEGRADED:
            if not row.degraded:
                return False
        elif reason != ANY and row.label != reason:
            return False
        return (language == ANY or row.original_language == language) and (
            where == ANY or row.target == where
        )

    return [row for row in rows if keep(row)]


def waited(seconds: float) -> str:
    return "just now" if seconds < 120 else duration(round(seconds))

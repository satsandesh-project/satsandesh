"""The weekly print digest (proposal: Thought for the Day and the printed week).

    GET /admin/digest?week=2026-W51&language=te    site admins only, with a signed token

Answers with a PDF (`application/pdf`, downloaded as `satsandesh-digest-<week>-<language>.pdf`),
not JSON: large type, one script, the week's announcements and thoughts for printing.

- `week` is an ISO week, Monday to Sunday. Left out, it is the current week. The week's edges are
  in the admin's own time zone, or Asia/Kolkata when they have none.
- `language` is the one language the page reads in. An announcement nobody translated prints in
  its original language and says so.
- A week with nothing in it is a calm page saying so, not an error (200).
- 422 for a malformed week or an unknown language; 403 for anyone but a site admin.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

DigestLanguage = Literal["te", "hi", "en"]
WEEK_PATTERN = r"^\d{4}-W(0[1-9]|[1-4]\d|5[0-3])$"
PDF_MEDIA_TYPE = "application/pdf"


class DigestQuery(BaseModel):
    """The query string of GET /admin/digest."""

    week: str | None = Field(default=None, pattern=WEEK_PATTERN, examples=["2026-W51"])
    language: DigestLanguage = "te"


class DigestItem(BaseModel):
    """One announcement or thought, as printed."""

    kind: Literal["announcement", "thought"]
    when: datetime = Field(description="When it was published (announcement) or for what day.")
    text: str
    language: str = Field(description="The language `text` is in.")
    translated: bool = Field(
        description="False when `text` is the original because no rendering exists in the "
        "digest's language."
    )


class DigestContent(BaseModel):
    """What the PDF is built from. Not sent over the wire: the gateway builds it from the
    database and hands it to the PDF writer, so the writer needs no database."""

    week: str
    week_start: date
    week_end: date
    timezone: str
    language: DigestLanguage
    announcements: list[DigestItem] = []
    thoughts: list[DigestItem] = []

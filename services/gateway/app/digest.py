"""GET /admin/digest: the week's announcements and thoughts as a printable PDF
(contracts/chat/digest.py). Nothing is stored and nothing is sent; this reads and prints.

**The week** is an ISO week, Monday to Sunday, in the admin's own time zone (Asia/Kolkata when
they have none), so "this week" is the admin's week and an announcement made at 23:30 on Sunday
is in it. Left out, `week` is the current one.

**Announcements** are the text messages in announcement circles that went out. One announcement
to several circles is several rows, made in one transaction with the same time; they print once.
Printed in the digest's language when a rendering exists, otherwise in the original, marked.

**Thoughts** are the published ones whose date falls in the week, in the digest's language when
rendered (English is the source text).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from contracts.chat.digest import (
    PDF_MEDIA_TYPE,
    WEEK_PATTERN,
    DigestContent,
    DigestItem,
    DigestLanguage,
)
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin_org import require_admin
from app.db.base import get_db
from app.db.models import Circle, Message, MessageRendering, Thought, ThoughtRendering
from app.db.models import User as DbUser
from app.db.repository import OUT_STATUSES
from app.digest_pdf import render_pdf

router = APIRouter(prefix="/admin", tags=["digest"])

DEFAULT_ZONE = "Asia/Kolkata"


def zone_of(user: DbUser) -> ZoneInfo:
    try:
        return ZoneInfo(user.timezone or DEFAULT_ZONE)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_ZONE)


def week_label(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def week_start(label: str) -> date:
    """The Monday of an ISO week label such as 2026-W51. Raises ValueError for a week the year
    does not have (2026 has no week 53)."""
    year, week = label.split("-W")
    return date.fromisocalendar(int(year), int(week), 1)


def _bounds(monday: date, zone: ZoneInfo) -> tuple[datetime, datetime]:
    """[start, end) in UTC: local midnight Monday to local midnight the next Monday."""
    start = datetime.combine(monday, time(), zone).astimezone(UTC)
    end = datetime.combine(monday + timedelta(days=7), time(), zone).astimezone(UTC)
    return start, end


def _primary(code: str | None) -> str | None:
    return code.split("-")[0].lower() if code else None


def _announcements(
    db: Session, start: datetime, end: datetime, language: str, zone: ZoneInfo
) -> list[DigestItem]:
    rows = db.execute(
        select(Message, DbUser.preferred_language)
        .join(Circle, Circle.id == Message.target_circle_id)
        .join(DbUser, DbUser.id == Message.author_id)
        .where(
            Circle.kind == "announcement",
            Message.kind == "text",
            Message.status.in_(OUT_STATUSES),
            Message.deleted_at.is_(None),
            Message.created_at >= start,
            Message.created_at < end,
        )
        .order_by(Message.created_at, Message.id)
    ).all()
    renderings = {
        (r.message_id, r.language): r.text
        for r in db.scalars(
            select(MessageRendering).where(
                MessageRendering.message_id.in_([m.id for m, _ in rows]),
                MessageRendering.language == language,
            )
        )
    }
    items, seen = [], set()
    for message, author_language in rows:
        key = (message.author_id, message.text, message.created_at)
        if key in seen:
            continue
        seen.add(key)
        original = _primary(message.source_lang) or _primary(author_language) or "und"
        rendered = renderings.get((message.id, language))
        if rendered is not None:
            text, text_language, translated = rendered, language, True
        else:
            text, text_language, translated = message.text, original, original == language
        items.append(
            DigestItem(
                kind="announcement",
                when=message.created_at.astimezone(zone),
                text=text,
                language=text_language,
                translated=translated,
            )
        )
    return items


def _thoughts(db: Session, monday: date, language: str, zone: ZoneInfo) -> list[DigestItem]:
    rows = db.scalars(
        select(Thought)
        .where(
            Thought.status == "published",
            Thought.date >= monday,
            Thought.date < monday + timedelta(days=7),
        )
        .order_by(Thought.date)
    ).all()
    renderings = {
        r.thought_id: r.text
        for r in db.scalars(
            select(ThoughtRendering).where(
                ThoughtRendering.thought_id.in_([t.id for t in rows]),
                ThoughtRendering.language == language,
            )
        )
    }
    items = []
    for thought in rows:
        rendered = renderings.get(thought.id)
        source = _primary(thought.source_language) or "und"
        if rendered is not None:
            text, text_language, translated = rendered, language, True
        else:
            text, text_language, translated = thought.text, source, source == language
        items.append(
            DigestItem(
                kind="thought",
                when=datetime.combine(thought.date, time(), zone),
                text=text,
                language=text_language,
                translated=translated,
            )
        )
    return items


def build_content(db: Session, *, monday: date, language: str, zone: ZoneInfo) -> DigestContent:
    start, end = _bounds(monday, zone)
    return DigestContent(
        week=week_label(monday),
        week_start=monday,
        week_end=monday + timedelta(days=6),
        timezone=zone.key,
        language=language,
        announcements=_announcements(db, start, end, language, zone),
        thoughts=_thoughts(db, monday, language, zone),
    )


@router.get("/digest", responses={200: {"content": {PDF_MEDIA_TYPE: {}}}})
def get_digest(
    week: str | None = Query(default=None, pattern=WEEK_PATTERN),
    language: DigestLanguage = "te",
    admin: DbUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Response:
    zone = zone_of(admin)
    if week is None:
        monday = datetime.now(zone).date()
        monday -= timedelta(days=monday.weekday())
    else:
        try:
            monday = week_start(week)
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=f"{week} is not a week of that year"
            ) from exc
    content = build_content(db, monday=monday, language=language, zone=zone)
    db.rollback()  # reads only: do not hold a transaction open while the PDF is made
    return Response(
        content=render_pdf(content),
        media_type=PDF_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="satsandesh-digest-{content.week}-{language}.pdf"'
        },
    )

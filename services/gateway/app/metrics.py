"""GET /admin/metrics: what an admin watches during the pilot (contracts/chat/metrics.py).

Read from the job queue, the moderation trail and the AI services' /health/ready; nothing
is stored. The thresholds are here, so the console only shows what this decides.

- p90 latency: message created to its first non-moderator verdict, for verdicts in the last
  24 h (nearest rank). Includes queue wait and retries; not rendering or the undo window.
- auto-allow: the share of those verdicts that were the classifier saying ALLOW.
- queue depth: jobs running, or queued and due now. Jobs scheduled for later do not count.
- failed jobs: dead jobs created in the last 24 h (a job keeps no time of death).
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
from contracts.chat.metrics import Metric, MetricsOut
from fastapi import APIRouter, Depends
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.admin_org import require_admin
from app.config import get_settings
from app.db.base import get_db
from app.db.models import Job, Message, ModerationEvent, User
from app.exemplars import false_hold_rate
from app.tls import ssl_context

router = APIRouter(prefix="/admin", tags=["metrics"])

WINDOW_HOURS = 24
MIN_SAMPLE = 20  # under this a percentage gets no colour
READY_TIMEOUT_S = 2.0

# (green up to and including, amber up to and including); beyond that is red.
QUEUE_DEPTH = (5, 20)
LATENCY_S = (60, 180)
FALSE_HOLD_PERCENT = (10, 30)
OLDEST_HOLD_S = (4 * 3600, 24 * 3600)
AUTO_ALLOW_PERCENT = (90, 75)  # higher is better: green from, amber from


def _at_most(value: float, limits: tuple[float, float]) -> str:
    return "green" if value <= limits[0] else "amber" if value <= limits[1] else "red"


def ai_urls() -> list[str]:
    """Each AI service this gateway calls, once."""
    s = get_settings()
    urls = [
        url or s.AI_SERVICE_URL
        for url in (s.AI_TRANSCRIBE_URL, s.AI_PIVOT_URL, s.AI_MODERATION_URL, s.AI_RENDER_URL)
    ]
    urls += s.AI_TRANSCRIBE_URLS_BY_LANGUAGE.values()
    return sorted({url.rstrip("/") for url in urls})


def is_ready(url: str) -> bool:
    try:
        response = httpx.get(
            f"{url}/health/ready",
            timeout=READY_TIMEOUT_S,
            trust_env=False,
            verify=ssl_context(),
        )
    except (httpx.HTTPError, httpx.InvalidURL):
        return False
    return response.status_code == 200


def _ai_readiness() -> Metric:
    urls = ai_urls()
    with ThreadPoolExecutor(max_workers=len(urls)) as pool:
        ready = sum(pool.map(is_ready, urls))
    status = "green" if ready == len(urls) else "red"
    return Metric(key="ai_readiness", status=status, value=ready, sample=len(urls))


def _queue_depth(db: Session, now: datetime) -> Metric:
    waiting = db.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            or_(
                Job.status == "running",
                and_(Job.status == "queued", Job.next_attempt_at <= now),
            )
        )
    )
    return Metric(key="queue_depth", status=_at_most(waiting, QUEUE_DEPTH), value=waiting)


def _first_verdicts(db: Session, since: datetime) -> list:
    """(actor_kind, action, seconds) for each message first ruled on since `since`."""
    recent = select(ModerationEvent.message_id).where(ModerationEvent.created_at >= since)
    first = (
        select(
            ModerationEvent.message_id,
            ModerationEvent.actor_kind,
            ModerationEvent.action,
            ModerationEvent.created_at.label("ruled_at"),
        )
        .where(ModerationEvent.actor_kind != "moderator", ModerationEvent.message_id.in_(recent))
        .distinct(ModerationEvent.message_id)
        .order_by(ModerationEvent.message_id, ModerationEvent.created_at, ModerationEvent.id)
        .subquery()
    )
    rows = db.execute(
        select(first.c.actor_kind, first.c.action, first.c.ruled_at, Message.created_at)
        .join(Message, Message.id == first.c.message_id)
        .where(first.c.ruled_at >= since)
    )
    return [(kind, action, (ruled - made).total_seconds()) for kind, action, ruled, made in rows]


def _latency(verdicts: list) -> Metric:
    seconds = sorted(row[2] for row in verdicts)
    if not seconds:
        return Metric(
            key="p90_latency_seconds", status="no_data", sample=0, window_hours=WINDOW_HOURS
        )
    p90 = seconds[math.ceil(0.9 * len(seconds)) - 1]
    return Metric(
        key="p90_latency_seconds",
        status=_at_most(p90, LATENCY_S),
        value=round(p90, 1),
        sample=len(seconds),
        window_hours=WINDOW_HOURS,
    )


def _auto_allow(verdicts: list) -> Metric:
    total = len(verdicts)
    allowed = sum(1 for kind, action, _ in verdicts if (kind, action) == ("classifier", "ALLOW"))
    percent = round(100 * allowed / total, 1) if total else None
    status = "no_data"
    if total >= MIN_SAMPLE:
        green, amber = AUTO_ALLOW_PERCENT
        status = "green" if percent >= green else "amber" if percent >= amber else "red"
    return Metric(
        key="auto_allow_percent",
        status=status,
        value=percent,
        sample=total,
        window_hours=WINDOW_HOURS,
    )


def _false_hold(db: Session, now: datetime) -> Metric:
    tile = false_hold_rate(db, now=now)
    percent = None if tile.rate is None else round(100 * tile.rate, 1)
    enough = tile.reviewed >= MIN_SAMPLE
    return Metric(
        key="false_hold_percent",
        status=_at_most(percent, FALSE_HOLD_PERCENT) if enough else "no_data",
        value=percent,
        sample=tile.reviewed,
        window_hours=tile.window_days * 24,
    )


def _oldest_hold(db: Session, now: datetime) -> Metric:
    held_at = (
        select(func.max(ModerationEvent.created_at))
        .where(
            ModerationEvent.message_id == Message.id,
            ModerationEvent.action.in_(("HOLD", "NUDGE")),
        )
        .scalar_subquery()
    )
    oldest, count = db.execute(
        select(func.min(func.coalesce(held_at, Message.created_at)), func.count()).where(
            Message.status == "held", Message.deleted_at.is_(None)
        )
    ).one()
    age = max(0, round((now - oldest).total_seconds())) if count else 0
    return Metric(
        key="oldest_hold_seconds", status=_at_most(age, OLDEST_HOLD_S), value=age, sample=count
    )


def _moderation_enabled() -> Metric:
    on = get_settings().PIPELINE_ENABLED
    return Metric(key="moderation_enabled", status="green" if on else "red", value=int(on))


def _failed_jobs(db: Session, since: datetime) -> Metric:
    dead = db.scalar(
        select(func.count()).select_from(Job).where(Job.status == "dead", Job.created_at >= since)
    )
    return Metric(
        key="failed_jobs",
        status="amber" if dead else "green",
        value=dead,
        window_hours=WINDOW_HOURS,
    )


def collect(db: Session, *, now: datetime | None = None) -> MetricsOut:
    now = now or datetime.now(UTC)
    since = now - timedelta(hours=WINDOW_HOURS)
    db.commit()  # no transaction is left open while the AI services are asked
    readiness = _ai_readiness()
    verdicts = _first_verdicts(db, since)
    metrics = [
        readiness,
        _queue_depth(db, now),
        _latency(verdicts),
        _auto_allow(verdicts),
        _false_hold(db, now),
        _oldest_hold(db, now),
        _moderation_enabled(),
        _failed_jobs(db, since),
    ]
    healthy = not any(m.status in ("amber", "red") for m in metrics)
    return MetricsOut(generated_at=now, healthy=healthy, metrics=metrics)


@router.get("/metrics", response_model=MetricsOut)
def get_metrics(_admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> MetricsOut:
    return collect(db)

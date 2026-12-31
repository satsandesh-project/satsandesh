"""Mock of contracts/chat/metrics.py: one fixed answer with every colour, so a dashboard
built against it shows each state."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from contracts.chat.metrics import Metric, MetricsOut
from contracts.chat.mock.admin_org import _require_admin

router = APIRouter(prefix="/admin", tags=["metrics"])

_METRICS = [
    Metric(key="ai_readiness", status="green", value=4, sample=4),
    Metric(key="queue_depth", status="green", value=2),
    Metric(key="p90_latency_seconds", status="amber", value=95, sample=40, window_hours=24),
    Metric(key="auto_allow_percent", status="green", value=93.5, sample=40, window_hours=24),
    Metric(key="false_hold_percent", status="no_data", sample=3, window_hours=720),
    Metric(key="oldest_hold_seconds", status="red", value=100_000),
    Metric(key="moderation_enabled", status="green", value=1),
    Metric(key="failed_jobs", status="green", value=0, window_hours=24),
]


@router.get("/metrics", response_model=MetricsOut)
def get_metrics(_admin: str = Depends(_require_admin)) -> MetricsOut:
    return MetricsOut(generated_at=datetime.now(timezone.utc), healthy=False, metrics=_METRICS)

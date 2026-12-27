"""Health and moderation dashboard: what an admin watches during the pilot.

    GET /admin/metrics    site admins only, with a signed token

The gateway decides each colour, so every client shows the same answer. `healthy` is false
when any metric is amber or red. `no_data` (too few cases, or nothing to measure) does not
make it false.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from contracts.chat.common import VersionedModel

MetricKey = Literal[
    "ai_readiness",
    "queue_depth",
    "p90_latency_seconds",
    "auto_allow_percent",
    "false_hold_percent",
    "oldest_hold_seconds",
    "moderation_enabled",
    "failed_jobs",
]
MetricStatus = Literal["green", "amber", "red", "no_data"]


class Metric(BaseModel):
    key: MetricKey
    status: MetricStatus
    value: float | None = Field(
        default=None,
        description="Unit is in the key. ai_readiness: services ready. moderation_enabled: 1 or 0.",
    )
    sample: int | None = Field(
        default=None, ge=0, description="Cases counted. ai_readiness: services asked."
    )
    window_hours: int | None = Field(default=None, description="Null for a right-now figure.")


class MetricsOut(VersionedModel):
    generated_at: datetime
    healthy: bool
    metrics: list[Metric]

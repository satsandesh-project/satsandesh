"""Where the Appeals page gets its appeals from (contracts/chat/appeals.py).

The same two backends as the review queue, chosen by the same environment (`CONSOLE_SOURCE`,
`CONSOLE_GATEWAY_URL`, `CONSOLE_GATEWAY_TOKEN`, `CONSOLE_GATEWAY_HEADERS`):

  FixtureAppealSource  -- a few made-up appeals, in memory. Needs nothing running.
  GatewayAppealSource  -- GET /moderation/appeals and POST /moderation/appeals/{id}/resolve, over
                          the review queue's own connection (so its token, its error wording and its
                          conflict handling), against the gateway or the chat mock.

Every payload is validated against the contract: a gateway on another version fails with words, not
as a broken row.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Protocol

from admin_console.source import (
    GatewayQueueSource,
    ReviewConflict,
    SourceError,
    build_source_from_env,
)
from contracts.chat.appeals import (
    QUARANTINE,
    AppealQueueItem,
    AppealQueueOut,
    AppealRecord,
    AppealResolveIn,
    AppealResolveOut,
    AppealStatus,
)
from contracts.chat.moderation import (
    ModerationAction,
    ModerationActorKind,
    ModerationEvent,
    ModerationLabel,
    ModerationQueueItem,
)

PAGE_SIZE = 100
MAX_PAGES = 20


def time_left(until: datetime, now: datetime | None = None) -> tuple[str, bool]:
    """(words, urgent) for how long a message's original is kept: "about 53 hours left", or
    "less than an hour left", or "the 72 hours are over". Urgent when under 12 hours."""
    left = until - (now or datetime.now(UTC))
    if left <= timedelta(0):
        return "the 72 hours are over", True
    hours = left.total_seconds() / 3600
    if hours < 1:
        return "less than an hour left", True
    count = round(hours)
    return f"about {count} hour{'' if count == 1 else 's'} left", hours < 12


class AppealSource(Protocol):
    label: str

    def fetch_open(self) -> list[AppealQueueItem]: ...

    def resolve(self, appeal_id: uuid.UUID, outcome: str, note: str | None) -> AppealResolveOut: ...


class GatewayAppealSource:
    """The real routes (or the chat mock's), over the review queue's connection."""

    def __init__(self, queue_source: GatewayQueueSource) -> None:
        self._q = queue_source
        self.label = queue_source.label

    def fetch_open(self) -> list[AppealQueueItem]:
        items: list[AppealQueueItem] = []
        seen: set[str] = set()
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            params: dict[str, str | int] = {"status": "open", "limit": PAGE_SIZE}
            if cursor is not None:
                params["cursor"] = cursor
            page = self._q._parse(
                AppealQueueOut, self._q._send("GET", "/moderation/appeals", params=params)
            )
            items.extend(page.items)
            if page.next_cursor is None:
                return items
            if page.next_cursor in seen:
                raise SourceError(
                    "The gateway returned the same page twice while loading the appeals; "
                    "stopping rather than showing an incomplete list."
                )
            seen.add(page.next_cursor)
            cursor = page.next_cursor
        raise SourceError(
            f"More than {MAX_PAGES * PAGE_SIZE} appeals are open, far past what this page is "
            "meant to show. Something upstream is wrong."
        )

    def resolve(self, appeal_id: uuid.UUID, outcome: str, note: str | None) -> AppealResolveOut:
        body = AppealResolveIn(outcome=outcome, note=note or None)
        return self._q._parse(
            AppealResolveOut,
            self._q._send(
                "POST",
                f"/moderation/appeals/{appeal_id}/resolve",
                json=body.model_dump(mode="json"),
            ),
        )


_DEMO_MODERATOR = uuid.UUID("00000000-0000-4000-8000-00000000d001")


def _sample(
    *, name, text, pivot, action, label, rationale, reason, hours_left, voice=False
) -> AppealQueueItem:
    now = datetime.now(UTC)
    held_at = now - (QUARANTINE - timedelta(hours=hours_left))
    message_id, author_id = uuid.uuid4(), uuid.uuid4()
    event = ModerationEvent(
        id=uuid.uuid4(),
        message_id=message_id,
        actor_kind=ModerationActorKind.CLASSIFIER,
        label=ModerationLabel(label),
        action=ModerationAction(action),
        confidence=0.81,
        rationale=rationale,
        policy_version="policy@sample",
        model_version="sample",
        created_at=held_at,
    )
    return AppealQueueItem(
        appeal=AppealRecord(
            id=uuid.uuid4(),
            message_id=message_id,
            appellant_id=author_id,
            appellant_display_name=name,
            status=AppealStatus.OPEN,
            reason=reason,
            created_at=held_at + timedelta(hours=2),
        ),
        message=ModerationQueueItem(
            message_id=message_id,
            author_id=author_id,
            author_display_name=name,
            target_type="circle",
            target_id=uuid.uuid4(),
            original_text=None if voice else text,
            original_language="te",
            transcript=text if voice else None,
            transcript_language="te" if voice else None,
            pivot_text_en=pivot,
            latest_event=event,
            event_count=1,
            created_at=held_at - timedelta(minutes=1),
            quarantine_until=held_at + QUARANTINE,
        ),
        quarantine_until=held_at + QUARANTINE,
    )


class FixtureAppealSource:
    """A few made-up appeals, in memory; nothing persists across a restart."""

    label = "Sample data (not connected to a gateway)"

    def __init__(self) -> None:
        samples = [
            _sample(
                name="Lakshmi",
                text="ఆ పూజారి చెప్పింది తప్పు, నేను ఒప్పుకోను.",
                pivot="What the priest said is wrong, I do not agree.",
                action="BLOCK",
                label="D_DISPUTATIONAL",
                rationale="Disagreement with a named person.",
                reason="I only meant I read it differently. I was not rude.",
                hours_left=61,
            ),
            _sample(
                name="Ramesh",
                text="రేపటి సత్సంగం ఆగిపోయింది అని విన్నాను.",
                pivot="I heard tomorrow's satsang is cancelled.",
                action="HOLD",
                label="B_ORGANIZATIONAL",
                rationale="A claim about the organisation that could not be checked.",
                reason="My neighbour told me. I wanted the others to know.",
                hours_left=9,
                voice=True,
            ),
        ]
        self._open = {item.appeal.id: item for item in samples}

    def fetch_open(self) -> list[AppealQueueItem]:
        return list(self._open.values())

    def resolve(self, appeal_id: uuid.UUID, outcome: str, note: str | None) -> AppealResolveOut:
        item = self._open.get(appeal_id)
        if item is None:
            raise ReviewConflict("This appeal was already answered by someone else.")
        del self._open[appeal_id]
        overturned = outcome == "overturned"
        record = item.appeal.model_copy(
            update={
                "status": AppealStatus(outcome),
                "resolved_at": datetime.now(UTC),
                "resolved_by": _DEMO_MODERATOR,
                "resolution_note": note or None,
            }
        )
        return AppealResolveOut(
            appeal=record,
            message_status="sent"
            if overturned
            else (
                "blocked" if item.message.latest_event.action is ModerationAction.BLOCK else "held"
            ),
            notice_sent=True,
        )


def build_appeal_source_from_env(env: dict[str, str] | None = None) -> AppealSource:
    """The same environment as the review queue, validated the same way."""
    chosen = build_source_from_env(env)
    if isinstance(chosen, GatewayQueueSource):
        return GatewayAppealSource(chosen)
    return FixtureAppealSource()


_source: AppealSource | None = None


def get_source() -> AppealSource:
    """Chosen on first use, not at import; replaceable by tests."""
    global _source
    if _source is None:
        _source = build_appeal_source_from_env()
    return _source


def set_source(source: AppealSource | None) -> None:
    global _source
    _source = source

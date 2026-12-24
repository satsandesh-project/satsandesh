"""Where the Erasure page gets its requests from (contracts/chat/mydata.py).

The same two backends as the organisation pages, chosen by the same environment (`CONSOLE_SOURCE`,
`CONSOLE_GATEWAY_URL`, `CONSOLE_GATEWAY_TOKEN`, `CONSOLE_GATEWAY_HEADERS`):

  FixtureErasureSource  -- a few made-up requests, in memory. Needs nothing running.
  GatewayErasureSource  -- GET /admin/erasure-requests and POST /admin/erasure-requests/{id}/decide,
                           over the organisation pages' own connection (so its admin token and its
                           error wording), against the gateway or the chat mock.

Every payload is validated against the contract: a gateway on another version fails with words, not
as a broken row. Erasing a person is not undoable, so the page asks twice; this module only does
what it is told.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Protocol

from admin_console.org.source import GatewayOrgSource, build_org_source_from_env
from admin_console.source import SourceError
from contracts.chat.mydata import (
    ERASED_DISPLAY_NAME,
    ErasureDecideIn,
    ErasureDecideOut,
    ErasureImpact,
    ErasureQueueItem,
    ErasureQueueOut,
    ErasureRecord,
    ErasureReport,
    ErasureStatus,
)

PAGE_SIZE = 100
MAX_PAGES = 20


class ErasureConflict(RuntimeError):
    """Someone else decided this request first, or it is no longer waiting."""


class ErasureSource(Protocol):
    label: str

    def fetch_pending(self) -> list[ErasureQueueItem]: ...

    def decide(
        self, request_id: uuid.UUID, decision: str, note: str | None
    ) -> ErasureDecideOut: ...


class GatewayErasureSource:
    """The real routes (or the chat mock's), over the organisation pages' connection."""

    def __init__(self, org_source: GatewayOrgSource) -> None:
        self._o = org_source
        self.label = org_source.label

    def fetch_pending(self) -> list[ErasureQueueItem]:
        items: list[ErasureQueueItem] = []
        seen: set[str] = set()
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            params: dict[str, str | int] = {"status": "pending", "limit": PAGE_SIZE}
            if cursor is not None:
                params["cursor"] = cursor
            page = self._o._parse(
                ErasureQueueOut, self._o._send("GET", "/admin/erasure-requests", params=params)
            )
            items.extend(page.items)
            if page.next_cursor is None:
                return items
            if page.next_cursor in seen:
                raise SourceError(
                    "The gateway returned the same page twice while loading the requests; "
                    "stopping rather than showing an incomplete list."
                )
            seen.add(page.next_cursor)
            cursor = page.next_cursor
        raise SourceError(
            f"More than {MAX_PAGES * PAGE_SIZE} erasure requests are waiting, far past what this "
            "page is meant to show. Something upstream is wrong."
        )

    def decide(self, request_id: uuid.UUID, decision: str, note: str | None) -> ErasureDecideOut:
        body = ErasureDecideIn(decision=decision, note=note or None)
        try:
            response = self._o._send(
                "POST",
                f"/admin/erasure-requests/{request_id}/decide",
                json=body.model_dump(mode="json"),
            )
        except SourceError as exc:
            # "already been decided" is the gateway's own wording for a request someone else got to
            if "already been decided" in str(exc):
                raise ErasureConflict(str(exc)) from exc
            raise
        return self._o._parse(ErasureDecideOut, response)


def _sample(
    name: str, language: str, reason: str | None, days_ago: int, impact
) -> ErasureQueueItem:
    return ErasureQueueItem(
        request=ErasureRecord(
            id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            user_display_name=name,
            user_language=language,
            status=ErasureStatus.PENDING,
            reason=reason,
            requested_at=datetime.now(UTC) - timedelta(days=days_ago),
        ),
        impact=impact,
    )


class FixtureErasureSource:
    """A few made-up requests, in memory; nothing persists across a restart."""

    label = "Sample data (not connected to a gateway)"

    def __init__(self) -> None:
        samples = [
            _sample(
                "Kamala Devi",
                "hi",
                "I am moving away and do not want my voice kept.",
                3,
                ErasureImpact(messages=42, voice_notes=11, questions=2, suggestions=1, circles=3),
            ),
            _sample(
                "Ravi Teja",
                "te",
                None,
                1,
                ErasureImpact(messages=5, voice_notes=0, questions=0, suggestions=0, circles=1),
            ),
        ]
        self._pending = {item.request.id: item for item in samples}

    def fetch_pending(self) -> list[ErasureQueueItem]:
        return list(self._pending.values())

    def decide(self, request_id: uuid.UUID, decision: str, note: str | None) -> ErasureDecideOut:
        item = self._pending.get(request_id)
        if item is None:
            raise ErasureConflict("This request has already been decided")
        if decision == "decline":
            if not (note or "").strip():
                raise SourceError("Say why, for the person to read")
            del self._pending[request_id]
            return ErasureDecideOut(
                request=item.request.model_copy(
                    update={
                        "status": ErasureStatus.DECLINED,
                        "decided_at": datetime.now(UTC),
                        "decision_note": (note or "").strip(),
                    }
                )
            )
        impact = item.impact
        del self._pending[request_id]
        return ErasureDecideOut(
            request=item.request.model_copy(
                update={
                    "status": ErasureStatus.COMPLETED,
                    "decided_at": datetime.now(UTC),
                    "user_display_name": ERASED_DISPLAY_NAME,
                    "reason": None,
                }
            ),
            report=ErasureReport(
                messages_erased=impact.messages if impact else 0,
                media_files_deleted=impact.voice_notes if impact else 0,
                questions_erased=impact.questions if impact else 0,
                suggestions_deleted=impact.suggestions if impact else 0,
                appeals_erased=0,
                memberships_removed=impact.circles if impact else 0,
                audit_rows_pseudonymised=0,
            ),
        )


def build_erasure_source_from_env(env: dict[str, str] | None = None) -> ErasureSource:
    """The same environment as the organisation pages, validated the same way."""
    chosen = build_org_source_from_env(env)
    if isinstance(chosen, GatewayOrgSource):
        return GatewayErasureSource(chosen)
    return FixtureErasureSource()


_source: ErasureSource | None = None


def get_source() -> ErasureSource:
    """Chosen on first use, not at import; replaceable by tests."""
    global _source
    if _source is None:
        _source = build_erasure_source_from_env()
    return _source


def set_source(source: ErasureSource | None) -> None:
    global _source
    _source = source

"""Immutable domain events for CQRS event sourcing and audit history (PS §9)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.domain.enums import HistoryEventType, Role


@dataclass(frozen=True, slots=True)
class DomainEvent:
    """Append-only domain event persisted in domain_events and projected to read views."""

    event_id: str
    stream_id: str
    sequence: int
    entity_id: str
    event_type: HistoryEventType
    stage: str
    actor: str
    role: Role
    timestamp: datetime
    note: str
    before_value: dict[str, Any] | None = None
    after_value: dict[str, Any] | None = None
    evidence_ids: tuple[str, ...] = ()

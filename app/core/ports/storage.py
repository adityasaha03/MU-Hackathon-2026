"""Persistence, notification, clock, and driving command ports (REQ-026)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from app.core.domain.enums import Role
from app.core.events.types import DomainEvent


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Result returned by the IncidentCommand driving port."""

    status_code: int
    payload: dict[str, Any]
    event_ids: tuple[str, ...] = ()


class AuditStore(Protocol):
    """Driven port for append-only event stream and optimistic concurrency."""

    async def append(
        self,
        events: tuple[DomainEvent, ...],
        expected_version: int | None = None,
    ) -> None: ...

    async def read_stream(self, stream_id: str) -> tuple[DomainEvent, ...]: ...


class NotificationPort(Protocol):
    """Driven port for deduplicated in-app or external notifications."""

    async def deliver(
        self,
        event_id: str,
        recipient: str,
        message: str,
        *,
        dispatch_key: str,
    ) -> bool: ...


class Clock(Protocol):
    """Driven port for wall-clock or deterministic replay time."""

    def now(self) -> datetime: ...


class IncidentCommand(Protocol):
    """Driving port invoked by FastAPI HTTP routes and Worker."""

    async def handle(
        self,
        command_name: str,
        payload: dict[str, Any],
        actor: str,
        role: Role,
    ) -> CommandResult: ...

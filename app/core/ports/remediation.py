"""RemediationPort for dry-run, execute, reconcile, and undo (R4, R5, R11, REQ-026)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from app.core.domain.models import RemediationAction


@dataclass(frozen=True, slots=True)
class RemediationOutcome:
    """Result of dry-run, execute, reconcile, or undo on a target."""

    action_id: str
    idempotency_key: str
    succeeded: bool
    status: str
    detail: str
    external_ref: str | None = None
    output: dict[str, Any] | None = None


class RemediationPort(Protocol):
    """Driven port for simulated-cluster and Git PR/CI/sync Saga remediation."""

    async def dry_run(self, action: RemediationAction) -> RemediationOutcome: ...

    async def execute(self, action: RemediationAction) -> RemediationOutcome: ...

    async def reconcile(self, idempotency_key: str) -> RemediationOutcome: ...

    async def undo(self, action: RemediationAction) -> RemediationOutcome: ...

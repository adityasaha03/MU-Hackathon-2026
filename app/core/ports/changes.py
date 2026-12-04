"""ChangeEventPort for querying the 4 normalized change sources (R10, REQ-026)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.core.domain.enums import ChangeSource
from app.core.domain.models import ConfigRevision


@dataclass(frozen=True, slots=True)
class ChangeBatch:
    """Normalized change-event query result listing all sources searched."""

    revisions: tuple[ConfigRevision, ...]
    sources_searched: tuple[ChangeSource, ...]
    unavailable_sources: dict[str, str]


class ChangeEventPort(Protocol):
    """Driven port for Git, GitOps sync, K8s audit, and feature-flag changes."""

    async def list_changes(
        self,
        *,
        repository: str | None = None,
        path: str | None = None,
        sources: tuple[ChangeSource, ...] | None = None,
        window_start: datetime | None = None,
        window_end: datetime | None = None,
    ) -> ChangeBatch: ...

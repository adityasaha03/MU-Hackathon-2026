"""Telemetry query ports: MetricsQuery, LogQuery, TraceQuery (R7, R9, REQ-026)."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from app.core.domain.models import EvidenceBatch


class MetricsQuery(Protocol):
    """Driven port for querying metric time series."""

    async def query(
        self,
        service: str,
        start: datetime,
        end: datetime,
        *,
        incident_id: str = "default",
        promql_override: str | None = None,
        limit: int = 1000,
    ) -> EvidenceBatch: ...


class LogQuery(Protocol):
    """Driven port for querying structured log lines."""

    async def query(
        self,
        service: str,
        start: datetime,
        end: datetime,
        *,
        incident_id: str = "default",
        logql_override: str | None = None,
        limit: int = 500,
    ) -> EvidenceBatch: ...


class TraceQuery(Protocol):
    """Driven port for querying distributed trace spans."""

    async def query(
        self,
        service: str,
        start: datetime,
        end: datetime,
        *,
        incident_id: str = "default",
        trace_id: str | None = None,
        traceql_override: str | None = None,
        limit: int = 200,
    ) -> EvidenceBatch: ...

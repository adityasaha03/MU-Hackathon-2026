"""Telemetry adapters package: OTel replay, PromQL/LogQL/TraceQL live adapters, and correlator."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal, Protocol


@dataclass(frozen=True, slots=True)
class QueryRecord:
    """Persisted record of an executed telemetry query for audit and clickable inspection."""

    backend: Literal["prometheus", "loki", "tempo", "fixture"]
    query_text: str
    interval_start: datetime
    interval_end: datetime
    clickable_url: str
    result_ids: tuple[str, ...] = ()
    error: str | None = None
    duration_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class EvidenceGap:
    """Explicitly recorded gap when telemetry is missing, degraded, or unjoinable."""

    gap_type: str
    backend: str
    description: str
    degraded: bool = True
    recoverable: bool = False


@dataclass(frozen=True, slots=True)
class MetricSample:
    """Single timestamped metric sample with optional exemplar trace link."""

    timestamp: datetime
    value: float
    exemplar_trace_id: str | None = None


@dataclass(frozen=True, slots=True)
class MetricSeries:
    """Normalized metric series preserving both canonical and original labels."""

    metric_name: str
    service: str
    labels: dict[str, str]
    raw_labels: dict[str, str]
    samples: tuple[MetricSample, ...]


@dataclass(frozen=True, slots=True)
class LogLine:
    """Normalized log entry with correlation identifiers."""

    timestamp: datetime
    service: str
    level: str
    message: str
    trace_id: str | None = None
    request_id: str | None = None
    attributes: dict[str, str] = field(default_factory=dict)
    raw_attributes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TraceSpan:
    """Normalized trace span supporting orphan CLIENT span detection."""

    trace_id: str
    span_id: str
    parent_span_id: str | None
    service: str
    operation: str
    kind: str  # CLIENT | SERVER | INTERNAL | PRODUCER | CONSUMER
    status_code: str  # OK | ERROR | UNSET
    http_status: int | None
    start_time: datetime
    duration_ms: float
    request_id: str | None = None
    attributes: dict[str, str] = field(default_factory=dict)
    raw_attributes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class EvidenceBatch:
    """Typed telemetry query result carrying signals, query records, and explicit gaps."""

    metrics: tuple[MetricSeries, ...] = ()
    logs: tuple[LogLine, ...] = ()
    traces: tuple[TraceSpan, ...] = ()
    queries: tuple[QueryRecord, ...] = ()
    gaps: tuple[EvidenceGap, ...] = ()
    degraded: bool = False


@dataclass(frozen=True, slots=True)
class QueryBounds:
    """Bounded query-load configuration (R9)."""

    max_window_hours: int = 72
    max_limit: int = 5000
    max_concurrency: int = 4
    max_queries_per_incident: int = 30
    timeout_seconds: float = 5.0


class IncidentQueryBudget:
    """Per-incident query counter and concurrency bulkhead."""

    def __init__(self, bounds: QueryBounds | None = None) -> None:
        self.bounds = bounds or QueryBounds()
        self._counts: dict[str, int] = {}
        self._semaphore = asyncio.Semaphore(self.bounds.max_concurrency)

    def try_consume(self, incident_id: str) -> bool:
        """Consume one query unit for an incident; return False if budget exceeded."""
        current = self._counts.get(incident_id, 0)
        if current >= self.bounds.max_queries_per_incident:
            return False
        self._counts[incident_id] = current + 1
        return True

    def remaining(self, incident_id: str) -> int:
        """Return remaining query budget for an incident."""
        return max(0, self.bounds.max_queries_per_incident - self._counts.get(incident_id, 0))

    def validate_window(self, start: datetime, end: datetime) -> str | None:
        """Validate time range against max_window_hours."""
        if end <= start:
            return f"Invalid query window: end ({end.isoformat()}) <= start ({start.isoformat()})"
        if (end - start) > timedelta(hours=self.bounds.max_window_hours):
            return (
                f"Query window {(end - start).total_seconds() / 3600:.1f}h exceeds "
                f"max_window_hours={self.bounds.max_window_hours}"
            )
        return None

    @property
    def semaphore(self) -> asyncio.Semaphore:
        """Concurrency bulkhead semaphore."""
        return self._semaphore


class CircuitBreaker:
    """Simple state-machine circuit breaker for outbound telemetry backends."""

    def __init__(self, failure_threshold: int = 3, reset_timeout_seconds: float = 60.0) -> None:
        self.failure_threshold = failure_threshold
        self.reset_timeout_seconds = reset_timeout_seconds
        self._failures = 0
        self._opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        """Return True if breaker is currently open and cooldown has not elapsed."""
        if self._opened_at is None:
            return False
        return (time.monotonic() - self._opened_at) < self.reset_timeout_seconds

    def allow_request(self) -> bool:
        """Return True when a call is permitted (closed or half-open)."""
        return not self.is_open

    def record_success(self) -> None:
        """Reset failure count and close breaker."""
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        """Increment failure count and open breaker if threshold reached."""
        self._failures += 1
        if self._failures >= self.failure_threshold:
            self._opened_at = time.monotonic()


class MetricsQuery(Protocol):
    """Port for querying metric time series."""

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
    """Port for querying log lines."""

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
    """Port for querying trace spans."""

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

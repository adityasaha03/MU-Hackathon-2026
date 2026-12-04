"""Fixture-backed implementations of MetricsQuery, LogQuery, TraceQuery, and ChangeEventPort."""

from __future__ import annotations

from datetime import datetime

from app.adapters.fixtures.loader import ScenarioBundle
from app.core.domain.enums import ChangeSource
from app.core.domain.models import EvidenceBatch, EvidenceGap, QueryRecord
from app.core.ports.changes import ChangeBatch


class FixtureMetricsQuery:
    """Fixture-backed MetricsQuery port implementation."""

    def __init__(self, bundle: ScenarioBundle) -> None:
        self._bundle = bundle

    async def query(
        self,
        service: str,
        start: datetime,
        end: datetime,
        *,
        incident_id: str = "default",
        promql_override: str | None = None,
        limit: int = 1000,
    ) -> EvidenceBatch:
        matched = tuple(m for m in self._bundle.metrics if m.service == service)[:limit]
        query_text = promql_override or f'fixture_metrics{{service="{service}"}}'
        qr = QueryRecord(
            backend="fixture",
            query_text=query_text,
            interval_start=start,
            interval_end=end,
            clickable_url=f"fixture://{self._bundle.scenario}/metrics/{service}",
            result_ids=tuple(f"{m.metric_name}:{m.service}" for m in matched),
        )
        gaps = (
            ()
            if matched
            else (
                EvidenceGap(
                    gap_type="EMPTY_RESULT",
                    backend="fixture",
                    description=f"No fixture metrics for service={service}",
                    degraded=False,
                    recoverable=True,
                ),
            )
        )
        return EvidenceBatch(metrics=matched, queries=(qr,), gaps=gaps)


class FixtureLogQuery:
    """Fixture-backed LogQuery port implementation."""

    def __init__(self, bundle: ScenarioBundle) -> None:
        self._bundle = bundle

    async def query(
        self,
        service: str,
        start: datetime,
        end: datetime,
        *,
        incident_id: str = "default",
        logql_override: str | None = None,
        limit: int = 500,
    ) -> EvidenceBatch:
        matched = tuple(
            line
            for line in self._bundle.logs
            if line.service == service and start <= line.timestamp <= end
        )[:limit]
        query_text = logql_override or f'{{service_name="{service}"}}'
        qr = QueryRecord(
            backend="fixture",
            query_text=query_text,
            interval_start=start,
            interval_end=end,
            clickable_url=f"fixture://{self._bundle.scenario}/logs/{service}",
            result_ids=tuple(f"{line.service}:{line.timestamp.isoformat()}" for line in matched),
        )
        gaps = (
            ()
            if matched
            else (
                EvidenceGap(
                    gap_type="EMPTY_RESULT",
                    backend="fixture",
                    description=f"No fixture logs for service={service}",
                    degraded=False,
                    recoverable=True,
                ),
            )
        )
        return EvidenceBatch(logs=matched, queries=(qr,), gaps=gaps)


class FixtureTraceQuery:
    """Fixture-backed TraceQuery port implementation."""

    def __init__(self, bundle: ScenarioBundle) -> None:
        self._bundle = bundle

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
    ) -> EvidenceBatch:
        matched = tuple(
            span
            for span in self._bundle.traces
            if (trace_id and span.trace_id == trace_id)
            or (not trace_id and span.service == service)
        )[:limit]
        query_text = traceql_override or f'fixture_traces{{service="{service}"}}'
        qr = QueryRecord(
            backend="fixture",
            query_text=query_text,
            interval_start=start,
            interval_end=end,
            clickable_url=f"fixture://{self._bundle.scenario}/traces/{service}",
            result_ids=tuple(f"{s.trace_id}:{s.span_id}" for s in matched),
        )
        gaps = (
            ()
            if matched
            else (
                EvidenceGap(
                    gap_type="EMPTY_RESULT",
                    backend="fixture",
                    description=f"No fixture traces for service={service}",
                    degraded=False,
                    recoverable=True,
                ),
            )
        )
        return EvidenceBatch(traces=matched, queries=(qr,), gaps=gaps)


class FixtureChangeEvent:
    """Fixture-backed ChangeEventPort covering all 4 change sources."""

    def __init__(self, bundle: ScenarioBundle) -> None:
        self._bundle = bundle

    async def list_changes(
        self,
        *,
        repository: str | None = None,
        path: str | None = None,
        sources: tuple[ChangeSource, ...] | None = None,
        window_start: datetime | None = None,
        window_end: datetime | None = None,
    ) -> ChangeBatch:
        searched = sources or (
            ChangeSource.GIT,
            ChangeSource.GITOPS,
            ChangeSource.K8S_AUDIT,
            ChangeSource.FEATURE_FLAG,
        )
        filtered = []
        for rev in self._bundle.revisions:
            if rev.source not in searched:
                continue
            if path and path not in rev.object_name:
                continue
            if window_start and rev.committed_at < window_start:
                continue
            if window_end and rev.committed_at > window_end:
                continue
            filtered.append(rev)
        return ChangeBatch(
            revisions=tuple(filtered),
            sources_searched=searched,
            unavailable_sources={},
        )

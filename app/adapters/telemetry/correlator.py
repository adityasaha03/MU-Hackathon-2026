"""Multi-signal telemetry correlator joining metrics, logs, and traces (R9)."""

from __future__ import annotations

from dataclasses import dataclass

from app.adapters.telemetry import (
    EvidenceBatch,
    EvidenceGap,
    LogLine,
    MetricSeries,
    TraceSpan,
)
from app.adapters.telemetry.tempo_adapter import TempoTraceAdapter


@dataclass(frozen=True, slots=True)
class CorrelatedIncidentEvidence:
    """Joined evidence bundle across metrics, logs, traces, orphan CLIENT spans, and gaps."""

    service: str
    trace_ids: tuple[str, ...]
    request_ids: tuple[str, ...]
    matched_metrics: tuple[MetricSeries, ...]
    matched_logs: tuple[LogLine, ...]
    matched_spans: tuple[TraceSpan, ...]
    orphan_client_spans: tuple[TraceSpan, ...]
    join_gaps: tuple[EvidenceGap, ...]


class TelemetryCorrelator:
    """Correlates metrics, logs, and traces by trace_id, x-request-id, exemplars, and labels."""

    def correlate(
        self,
        service: str,
        *,
        metrics_batch: EvidenceBatch,
        logs_batch: EvidenceBatch,
        traces_batch: EvidenceBatch,
    ) -> CorrelatedIncidentEvidence:
        """Join 3-signal EvidenceBatches and surface orphan CLIENT spans + missing-link gaps."""
        spans = list(traces_batch.traces)
        logs = list(logs_batch.logs)
        metrics = list(metrics_batch.metrics)

        span_trace_ids = {s.trace_id for s in spans if s.trace_id}
        log_trace_ids = {line.trace_id for line in logs if line.trace_id}
        exemplar_trace_ids = {
            sample.exemplar_trace_id
            for series in metrics
            for sample in series.samples
            if sample.exemplar_trace_id
        }

        all_trace_ids = sorted(span_trace_ids | log_trace_ids | exemplar_trace_ids)
        request_ids = sorted(
            {s.request_id for s in spans if s.request_id}
            | {line.request_id for line in logs if line.request_id}
        )

        orphan_clients = TempoTraceAdapter.detect_orphan_client_spans(spans)
        join_gaps: list[EvidenceGap] = [
            *metrics_batch.gaps,
            *logs_batch.gaps,
            *traces_batch.gaps,
        ]

        # Report explicit join gaps when logs or exemplars reference a trace_id missing from Tempo
        for tid in sorted(log_trace_ids - span_trace_ids):
            join_gaps.append(
                EvidenceGap(
                    gap_type="MISSING_JOIN_LINK",
                    backend="tempo",
                    description=f"Log line references trace_id={tid} not found in trace spans",
                    degraded=False,
                    recoverable=False,
                )
            )
        for tid in sorted(exemplar_trace_ids - span_trace_ids):
            join_gaps.append(
                EvidenceGap(
                    gap_type="MISSING_JOIN_LINK",
                    backend="tempo",
                    description=(
                        f"Metric exemplar references trace_id={tid} not found in trace spans"
                    ),
                    degraded=False,
                    recoverable=False,
                )
            )

        # Match signals by canonical service label or trace/request IDs
        matched_metrics = tuple(
            m
            for m in metrics
            if m.service == service
            or m.labels.get("service.name") == service
            or any(s.exemplar_trace_id in span_trace_ids for s in m.samples if s.exemplar_trace_id)
        )
        matched_logs = tuple(
            line
            for line in logs
            if line.service == service
            or (line.trace_id is not None and line.trace_id in span_trace_ids)
            or (line.request_id is not None and line.request_id in request_ids)
        )
        matched_spans = tuple(
            s
            for s in spans
            if s.service == service
            or s.trace_id in log_trace_ids
            or s.trace_id in exemplar_trace_ids
            or s in orphan_clients
        )

        return CorrelatedIncidentEvidence(
            service=service,
            trace_ids=tuple(all_trace_ids),
            request_ids=tuple(request_ids),
            matched_metrics=matched_metrics,
            matched_logs=matched_logs,
            matched_spans=matched_spans,
            orphan_client_spans=tuple(orphan_clients),
            join_gaps=tuple(join_gaps),
        )

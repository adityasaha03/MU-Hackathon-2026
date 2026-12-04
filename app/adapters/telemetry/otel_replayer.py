"""OpenTelemetry fixture replayer with idempotent watermarks, bounded spool, and fault detection."""

from __future__ import annotations

import hashlib
import re
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from app.adapters.telemetry import (
    EvidenceGap,
    LogLine,
    MetricSeries,
    TraceSpan,
)

_TRACEPARENT_RE = re.compile(r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$")
_ZERO_TRACE_ID = "0" * 32


@dataclass(frozen=True, slots=True)
class ReplayWatermark:
    """Tracks replay progress per source to prevent double-counting on resume."""

    source_id: str
    last_sequence: int
    last_timestamp: datetime
    dedup_keys_count: int


@dataclass(frozen=True, slots=True)
class ReplayResult:
    """Outcome of replaying telemetry signals through the OTel Collector."""

    source_id: str
    accepted_metrics: int
    accepted_logs: int
    accepted_traces: int
    skipped_duplicates: int
    spooled_batches: int
    degraded: bool
    gaps: tuple[EvidenceGap, ...] = ()
    watermark: ReplayWatermark | None = None


@dataclass(slots=True)
class _SpooledPayload:
    signal_type: str
    dedup_key: str
    payload: dict[str, Any]
    attempts: int = 0


def normalize_attributes(raw: dict[str, str]) -> dict[str, str]:
    """Normalize legacy OTel/Istio attributes while leaving raw dict untouched."""
    normalized = dict(raw)
    mappings = (
        ("http.status_code", "http.response.status_code"),
        ("response_code", "http.response.status_code"),
        ("http.target", "url.path"),
        ("net.peer.name", "server.address"),
    )
    for old_key, new_key in mappings:
        if old_key in raw and new_key not in normalized:
            normalized[new_key] = raw[old_key]
    return normalized


def is_valid_traceparent(traceparent: str | None) -> bool:
    """Validate W3C traceparent format and reject all-zero trace IDs."""
    if not traceparent:
        return False
    if not _TRACEPARENT_RE.match(traceparent.strip()):
        return False
    parts = traceparent.strip().split("-")
    return parts[1] != _ZERO_TRACE_ID and parts[2] != "0" * 16


class OTelReplayer:
    """Idempotent OTLP HTTP replayer with bounded retry spool and fault detection (R7)."""

    def __init__(
        self,
        otlp_http_endpoint: str = "http://localhost:4318",
        *,
        max_spool_size: int = 100,
        max_retries: int = 3,
        timeout_seconds: float = 5.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._endpoint = otlp_http_endpoint.rstrip("/")
        self._max_spool_size = max_spool_size
        self._max_retries = max_retries
        self._timeout = timeout_seconds
        self._external_client = client
        self._seen_keys: set[str] = set()
        self._watermarks: dict[str, ReplayWatermark] = {}
        self._spool: deque[_SpooledPayload] = deque(maxlen=max_spool_size)
        self._outage_started_at: datetime | None = None

    @staticmethod
    def compute_dedup_key(source_id: str, signal_type: str, record_id: str) -> str:
        """Compute deterministic deduplication key."""
        raw = f"{source_id}:{signal_type}:{record_id}".encode()
        return hashlib.sha256(raw).hexdigest()

    def get_watermark(self, source_id: str) -> ReplayWatermark | None:
        """Return current watermark for a replay source."""
        return self._watermarks.get(source_id)

    def detect_signal_faults(
        self,
        *,
        metrics: Sequence[MetricSeries] = (),
        logs: Sequence[LogLine] = (),
        traces: Sequence[TraceSpan] = (),
        traceparents: Sequence[str] = (),
        expected_exemplars: bool = False,
    ) -> list[EvidenceGap]:
        """Detect broken traceparent, split tail sampler, and dropped exemplars."""
        gaps: list[EvidenceGap] = []

        for tp in traceparents:
            if not is_valid_traceparent(tp):
                gaps.append(
                    EvidenceGap(
                        gap_type="BROKEN_TRACEPARENT",
                        backend="otel-collector",
                        description=f"Invalid or zero W3C traceparent header detected: {tp!r}",
                        degraded=True,
                        recoverable=False,
                    )
                )

        # Split tail sampler: trace has CLIENT error span or child span without root SERVER/CLIENT
        by_trace: dict[str, list[TraceSpan]] = {}
        for span in traces:
            by_trace.setdefault(span.trace_id, []).append(span)
        for trace_id, spans in by_trace.items():
            span_ids = {s.span_id for s in spans}
            has_orphan_parent = any(
                s.parent_span_id is not None and s.parent_span_id not in span_ids for s in spans
            )
            if has_orphan_parent and len(spans) == 1:
                gaps.append(
                    EvidenceGap(
                        gap_type="SPLIT_TAIL_SAMPLER",
                        backend="tempo",
                        description=(
                            f"Trace {trace_id} has child span {spans[0].span_id} "
                            f"missing parent {spans[0].parent_span_id} (split tail sampler)"
                        ),
                        degraded=True,
                        recoverable=False,
                    )
                )

        if expected_exemplars:
            for series in metrics:
                has_positive = any(s.value > 0 for s in series.samples)
                has_exemplar = any(s.exemplar_trace_id is not None for s in series.samples)
                if has_positive and not has_exemplar:
                    gaps.append(
                        EvidenceGap(
                            gap_type="DROPPED_EXEMPLAR",
                            backend="prometheus",
                            description=(
                                f"Metric {series.metric_name} for {series.service} "
                                "has non-zero samples without exemplar trace_id"
                            ),
                            degraded=True,
                            recoverable=False,
                        )
                    )

        return gaps

    async def _post_otlp(self, path: str, payload: dict[str, Any]) -> tuple[bool, str | None]:
        """Send OTLP JSON payload to Collector HTTP endpoint."""
        url = f"{self._endpoint}{path}"
        if self._external_client is not None:
            try:
                resp = await self._external_client.post(url, json=payload, timeout=self._timeout)
                if resp.status_code >= 400:
                    return False, f"OTLP HTTP {resp.status_code}"
                return True, None
            except httpx.HTTPError as exc:
                return False, str(exc)

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            try:
                resp = await client.post(url, json=payload)
                if resp.status_code >= 400:
                    return False, f"OTLP HTTP {resp.status_code}"
                return True, None
            except httpx.HTTPError as exc:
                return False, str(exc)

    async def replay_batch(
        self,
        source_id: str,
        *,
        sequence: int,
        metrics: Sequence[MetricSeries] = (),
        logs: Sequence[LogLine] = (),
        traces: Sequence[TraceSpan] = (),
        traceparents: Sequence[str] = (),
        expected_exemplars: bool = False,
        now: datetime | None = None,
    ) -> ReplayResult:
        """Replay a batch idempotently through OTel Collector with bounded spool fallback."""
        current_time = now or datetime.now(UTC)
        metrics_list = list(metrics)
        logs_list = list(logs)
        traces_list = list(traces)

        gaps = self.detect_signal_faults(
            metrics=metrics_list,
            logs=logs_list,
            traces=traces_list,
            traceparents=traceparents,
            expected_exemplars=expected_exemplars,
        )

        skipped = 0
        accepted_m = 0
        accepted_l = 0
        accepted_t = 0
        spooled = 0

        items: list[tuple[str, str, dict[str, Any]]] = []
        for idx, m in enumerate(metrics_list):
            rec_id = f"{sequence}:m:{m.metric_name}:{m.service}:{idx}"
            key = self.compute_dedup_key(source_id, "metrics", rec_id)
            if key in self._seen_keys:
                skipped += 1
                continue
            items.append(("metrics", key, {"resourceMetrics": [{"metric": m.metric_name}]}))

        for idx, log in enumerate(logs_list):
            rec_id = f"{sequence}:l:{log.service}:{log.timestamp.isoformat()}:{idx}"
            key = self.compute_dedup_key(source_id, "logs", rec_id)
            if key in self._seen_keys:
                skipped += 1
                continue
            items.append(
                ("logs", key, {"resourceLogs": [{"service": log.service, "body": log.message}]})
            )

        for span in traces_list:
            rec_id = f"{span.trace_id}:{span.span_id}"
            key = self.compute_dedup_key(source_id, "traces", rec_id)
            if key in self._seen_keys:
                skipped += 1
                continue
            items.append(
                (
                    "traces",
                    key,
                    {"resourceSpans": [{"traceId": span.trace_id, "spanId": span.span_id}]},
                )
            )

        collector_failed = False
        for sig, key, payload in items:
            ok, err = await self._post_otlp(f"/v1/{sig}", payload)
            if ok:
                self._seen_keys.add(key)
                self._outage_started_at = None
                if sig == "metrics":
                    accepted_m += 1
                elif sig == "logs":
                    accepted_l += 1
                else:
                    accepted_t += 1
            else:
                collector_failed = True
                if self._outage_started_at is None:
                    self._outage_started_at = current_time
                self._spool.append(
                    _SpooledPayload(signal_type=sig, dedup_key=key, payload=payload, attempts=1)
                )
                spooled += 1
                outage_seconds = (current_time - self._outage_started_at).total_seconds()
                gaps.append(
                    EvidenceGap(
                        gap_type="COLLECTOR_OUTAGE",
                        backend="otel-collector",
                        description=(
                            f"OTel Collector unreachable ({err}); spooled {sig} "
                            f"(outage_duration={outage_seconds:.0f}s)"
                        ),
                        degraded=True,
                        recoverable=outage_seconds < 90.0,
                    )
                )

        watermark = ReplayWatermark(
            source_id=source_id,
            last_sequence=max(sequence, self._watermarks[source_id].last_sequence)
            if source_id in self._watermarks
            else sequence,
            last_timestamp=current_time,
            dedup_keys_count=len(self._seen_keys),
        )
        self._watermarks[source_id] = watermark

        return ReplayResult(
            source_id=source_id,
            accepted_metrics=accepted_m,
            accepted_logs=accepted_l,
            accepted_traces=accepted_t,
            skipped_duplicates=skipped,
            spooled_batches=spooled,
            degraded=collector_failed or bool(gaps),
            gaps=tuple(gaps),
            watermark=watermark,
        )

    async def flush_spool(self) -> int:
        """Retry spooled payloads up to max_retries; return count flushed."""
        flushed = 0
        remaining: deque[_SpooledPayload] = deque(maxlen=self._max_spool_size)
        while self._spool:
            item = self._spool.popleft()
            if item.dedup_key in self._seen_keys:
                continue
            ok, _ = await self._post_otlp(f"/v1/{item.signal_type}", item.payload)
            if ok:
                self._seen_keys.add(item.dedup_key)
                flushed += 1
            elif item.attempts < self._max_retries:
                item.attempts += 1
                remaining.append(item)
        self._spool = remaining
        return flushed

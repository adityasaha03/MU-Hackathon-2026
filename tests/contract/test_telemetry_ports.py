"""Contract tests for telemetry ports, live adapters, OTel replayer, and correlator."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import yaml
from app.adapters.telemetry import (
    CircuitBreaker,
    EvidenceBatch,
    IncidentQueryBudget,
    LogLine,
    MetricSample,
    MetricSeries,
    QueryBounds,
    QueryRecord,
    TraceSpan,
)
from app.adapters.telemetry.correlator import TelemetryCorrelator
from app.adapters.telemetry.loki_adapter import LokiLogAdapter
from app.adapters.telemetry.otel_replayer import OTelReplayer, normalize_attributes
from app.adapters.telemetry.prometheus_adapter import PrometheusMetricsAdapter
from app.adapters.telemetry.tempo_adapter import TempoTraceAdapter


class _FixtureMetricsAdapter:
    """In-memory fixture adapter implementing MetricsQuery contract for parity checks."""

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
        sample = MetricSample(timestamp=start, value=5.0, exemplar_trace_id="t-1")
        series = MetricSeries(
            metric_name="http_requests_total",
            service=service,
            labels={"service": service, "http.response.status_code": "503"},
            raw_labels={"service": service, "status_code": "503"},
            samples=(sample,),
        )
        qr = QueryRecord(
            backend="fixture",
            query_text=promql_override or f"fixture:{service}",
            interval_start=start,
            interval_end=end,
            clickable_url="fixture://metrics",
            result_ids=("http_requests_total:payments-api:0",),
        )
        return EvidenceBatch(metrics=(series,), queries=(qr,))


def test_telemetry_yaml_configs_valid() -> None:
    """Collector, Prometheus, Loki, and Tempo configs parse cleanly with required pipelines."""
    root = Path(__file__).resolve().parents[2] / "infra"
    collector = yaml.safe_load((root / "collector" / "otel-collector-config.yaml").read_text())
    assert "otlp" in collector["receivers"]
    assert "prometheus" in collector["receivers"]
    for proc in ("memory_limiter", "resource", "transform/semconv", "tail_sampling", "batch"):
        assert proc in collector["processors"]
    assert collector["service"]["pipelines"]["traces"]["processors"][-1] == "batch"

    prom = yaml.safe_load((root / "prometheus" / "prometheus.yml").read_text())
    assert prom["storage"]["tsdb"]["out_of_order_time_window"] == "72h"
    assert prom["storage"]["exemplars"]["max_exemplars"] >= 1000

    loki = yaml.safe_load((root / "loki" / "loki-config.yaml").read_text())
    assert loki["limits_config"]["reject_old_samples"] is False

    tempo = yaml.safe_load((root / "tempo" / "tempo-config.yaml").read_text())
    assert "otlp" in tempo["distributor"]["receivers"]


@pytest.mark.asyncio
async def test_fixture_and_live_metrics_adapter_contract_parity() -> None:
    """Fixture and Live PrometheusMetricsAdapter return structurally identical EvidenceBatch."""
    start = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    end = start + timedelta(minutes=5)

    def handler(request: httpx.Request) -> httpx.Response:
        assert "/api/v1/query_range" in str(request.url)
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "matrix",
                    "result": [
                        {
                            "metric": {
                                "__name__": "http_requests_total",
                                "service": "payments-api",
                                "status_code": "503",
                            },
                            "values": [[start.timestamp(), "5.0"]],
                        }
                    ],
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        live = PrometheusMetricsAdapter("http://prom:9090", client=client)
        fixture = _FixtureMetricsAdapter()

        live_batch = await live.query("payments-api", start, end, incident_id="INC-1")
        fix_batch = await fixture.query("payments-api", start, end, incident_id="INC-1")

    assert not live_batch.degraded
    assert len(live_batch.metrics) == len(fix_batch.metrics) == 1
    assert live_batch.metrics[0].service == fix_batch.metrics[0].service == "payments-api"
    assert live_batch.queries[0].backend == "prometheus"
    assert "payments-api" in live_batch.queries[0].query_text
    assert live_batch.queries[0].clickable_url.startswith("http://prom:9090/graph?")


@pytest.mark.asyncio
async def test_loki_and_tempo_live_adapters_with_orphan_client_span() -> None:
    """LokiLogAdapter and TempoTraceAdapter parse signals and detect orphan CLIENT spans."""
    start = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    end = start + timedelta(minutes=5)
    ns = str(int(start.timestamp() * 1_000_000_000))

    def loki_handler(_request: httpx.Request) -> httpx.Response:
        body = json.dumps(
            {
                "message": "upstream_rq_pending_overflow",
                "trace_id": "t-123",
                "x-request-id": "REQ-00001",
            }
        )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "result": [
                        {
                            "stream": {"service_name": "payments-api", "level": "ERROR"},
                            "values": [[ns, body]],
                        }
                    ]
                },
            },
        )

    def tempo_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "spans": [
                    {
                        "traceId": "t-123",
                        "spanId": "s-client-1",
                        "parentSpanId": None,
                        "serviceName": "payments-api",
                        "name": "POST /ledger/debit",
                        "kind": "CLIENT",
                        "status": "ERROR",
                        "startTimeUnixNano": int(start.timestamp() * 1_000_000_000),
                        "endTimeUnixNano": int(
                            (start + timedelta(milliseconds=12)).timestamp() * 1_000_000_000
                        ),
                        "attributes": {"http.status_code": "503", "x-request-id": "REQ-00001"},
                    }
                ]
            },
        )

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(loki_handler)) as loki_client,
        httpx.AsyncClient(transport=httpx.MockTransport(tempo_handler)) as tempo_client,
    ):
        loki = LokiLogAdapter("http://loki:3100", client=loki_client)
        tempo = TempoTraceAdapter("http://tempo:3200", client=tempo_client)

        logs_batch = await loki.query("payments-api", start, end, incident_id="INC-2")
        traces_batch = await tempo.query("payments-api", start, end, incident_id="INC-2")

    assert len(logs_batch.logs) == 1
    assert logs_batch.logs[0].trace_id == "t-123"
    assert len(traces_batch.traces) == 1
    assert traces_batch.traces[0].http_status == 503
    assert any(g.gap_type == "ORPHAN_CLIENT_SPAN" for g in traces_batch.gaps)

    correlated = TelemetryCorrelator().correlate(
        "payments-api",
        metrics_batch=EvidenceBatch(),
        logs_batch=logs_batch,
        traces_batch=traces_batch,
    )
    assert correlated.trace_ids == ("t-123",)
    assert correlated.request_ids == ("REQ-00001",)
    assert len(correlated.orphan_client_spans) == 1


@pytest.mark.asyncio
async def test_circuit_breaker_opens_on_503_and_returns_degraded_gap() -> None:
    """Backend HTTP 503 opens circuit breaker and returns degraded gap without crashing."""
    start = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    end = start + timedelta(minutes=5)
    calls = 0

    def fail_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, text="Service Unavailable")

    breaker = CircuitBreaker(failure_threshold=2, reset_timeout_seconds=60.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as client:
        prom = PrometheusMetricsAdapter("http://prom:9090", breaker=breaker, client=client)
        b1 = await prom.query("payments-api", start, end, incident_id="INC-CB")
        b2 = await prom.query("payments-api", start, end, incident_id="INC-CB")
        b3 = await prom.query("payments-api", start, end, incident_id="INC-CB")

    assert calls == 2  # 3rd call blocked by open breaker
    assert b1.degraded and b2.degraded and b3.degraded
    assert b3.gaps[0].gap_type == "BACKEND_UNAVAILABLE"
    assert "OPEN" in b3.gaps[0].description


@pytest.mark.asyncio
async def test_query_budget_exceeded_returns_gap() -> None:
    """Exceeding per-incident query budget or window returns QUERY_BUDGET_EXCEEDED gap."""
    start = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    end = start + timedelta(minutes=5)
    budget = IncidentQueryBudget(QueryBounds(max_window_hours=24, max_queries_per_incident=1))

    def ok_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "success", "data": {"result": []}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        prom = PrometheusMetricsAdapter("http://prom:9090", budget=budget, client=client)
        # Window > 24h rejected
        too_wide = await prom.query(
            "payments-api", start, start + timedelta(hours=48), incident_id="INC-B"
        )
        assert too_wide.degraded
        assert too_wide.gaps[0].gap_type == "QUERY_BUDGET_EXCEEDED"

        # 1st valid query succeeds, 2nd exceeds budget
        first = await prom.query("payments-api", start, end, incident_id="INC-B")
        second = await prom.query("payments-api", start, end, incident_id="INC-B")
        assert not first.degraded
        assert second.degraded
        assert second.gaps[0].gap_type == "QUERY_BUDGET_EXCEEDED"


@pytest.mark.asyncio
async def test_otel_replayer_dedup_faults_and_90s_outage() -> None:
    """Replayer deduplicates repeats, detects faults/90s outage, and flushes spool."""
    t0 = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    span = TraceSpan(
        trace_id="t-abc",
        span_id="s-child",
        parent_span_id="s-missing-parent",
        service="ledger-service",
        operation="POST /debit",
        kind="SERVER",
        status_code="ERROR",
        http_status=503,
        start_time=t0,
        duration_ms=5.0,
    )
    metric = MetricSeries(
        metric_name="http_requests_total",
        service="payments-api",
        labels=normalize_attributes({"http.status_code": "503"}),
        raw_labels={"http.status_code": "503"},
        samples=(MetricSample(timestamp=t0, value=10.0, exemplar_trace_id=None),),
    )
    log = LogLine(
        timestamp=t0,
        service="payments-api",
        level="ERROR",
        message="fail",
        trace_id="t-missing",
    )

    collector_up = True

    def otlp_handler(_request: httpx.Request) -> httpx.Response:
        if collector_up:
            return httpx.Response(200, json={})
        return httpx.Response(503, text="collector down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(otlp_handler)) as client:
        replayer = OTelReplayer("http://collector:4318", client=client)

        r1 = await replayer.replay_batch(
            "case-A",
            sequence=1,
            metrics=[metric],
            logs=[log],
            traces=[span],
            traceparents=["00-00000000000000000000000000000000-1111111111111111-01"],
            expected_exemplars=True,
            now=t0,
        )
        assert r1.accepted_metrics == 1
        assert r1.accepted_logs == 1
        assert r1.accepted_traces == 1
        gap_types = {g.gap_type for g in r1.gaps}
        assert {"BROKEN_TRACEPARENT", "SPLIT_TAIL_SAMPLER", "DROPPED_EXEMPLAR"} <= gap_types

        # Replay same sequence again -> zero double-counting
        r_dup = await replayer.replay_batch(
            "case-A",
            sequence=1,
            metrics=[metric],
            logs=[log],
            traces=[span],
            now=t0 + timedelta(seconds=10),
        )
        assert r_dup.skipped_duplicates == 3
        assert r_dup.accepted_metrics == 0

        # Simulate 90s Collector outage
        collector_up = False
        m2 = MetricSeries(
            metric_name="http_requests_total",
            service="payments-api",
            labels={},
            raw_labels={},
            samples=(MetricSample(timestamp=t0 + timedelta(seconds=20), value=1.0),),
        )
        await replayer.replay_batch(
            "case-A", sequence=2, metrics=[m2], now=t0 + timedelta(seconds=20)
        )
        r_90s = await replayer.replay_batch(
            "case-A", sequence=3, metrics=[m2], now=t0 + timedelta(seconds=115)
        )
        assert r_90s.degraded
        outage_gaps = [g for g in r_90s.gaps if g.gap_type == "COLLECTOR_OUTAGE"]
        assert outage_gaps and not outage_gaps[-1].recoverable

        # Collector recovers -> spool flushes
        collector_up = True
        flushed = await replayer.flush_spool()
        assert flushed == 2

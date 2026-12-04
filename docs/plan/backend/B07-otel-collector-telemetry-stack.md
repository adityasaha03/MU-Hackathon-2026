> **Purpose:** Configure the real OpenTelemetry Collector contrib, Prometheus, Loki, and Tempo stack plus live PromQL/LogQL/TraceQL query adapters and bounded query-load control (`R7`, `R9`).
> **Who may edit:** Claiming agent (`feat/B07-otel-collector-telemetry-stack`).
> **When to read:** After `S00` merges (Lane C).

# B07: Real OTel Collector, Telemetry Backends & Live Query Adapters (R7, R9)

Priority: P0 | Estimate: 90m | Needs: S00 | Contract: S01 | Requirements: REQ-015, REQ-017, REQ-026

## Goal
Run a real OpenTelemetry Collector (`contrib`: `otlp` + `prometheus` receivers; `memory_limiter`, `batch`, `resource`, `transform`, `tail_sampling`) exporting to Prometheus, Loki, and Tempo, plus live `MetricsQuery`, `LogQuery`, and `TraceQuery` adapters implementing bounded PromQL/LogQL/TraceQL queries, joins (`trace_id`, `x-request-id`, exemplars), gap reporting, and OTel fixture replay.

## Read first
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-015`, `REQ-017`)
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) §§1, 3
- [docs/inputs/problem-statement.pdf](../../inputs/problem-statement.pdf) §18 (R7, R9), Fig. 8, §19
- [docs/inputs/master-plan.md](../../inputs/master-plan.md) §5 (R7, R9)

## Owns
- `infra/collector/otel-collector-config.yaml`
- `infra/prometheus/prometheus.yml`
- `infra/loki/loki-config.yaml`
- `infra/tempo/tempo-config.yaml`
- `app/adapters/telemetry/otel_replayer.py` (replays fixture spans/logs/metrics through Collector OTLP/Prom endpoints without double-counting)
- `app/adapters/telemetry/prometheus_adapter.py` (`PromQL` live `MetricsQuery` + circuit breaker/budget)
- `app/adapters/telemetry/loki_adapter.py` (`LogQL` live `LogQuery` + circuit breaker/budget)
- `app/adapters/telemetry/tempo_adapter.py` (`TraceQL` live `TraceQuery` + orphan CLIENT span + gap reporting)
- `app/adapters/telemetry/correlator.py` (joins by `trace_id`, `x-request-id`, exemplars, normalized labels)
- `app/adapters/telemetry/__init__.py`
- `tests/contract/test_telemetry_ports.py`

## Interface
- Implements `MetricsQuery`, `LogQuery`, and `TraceQuery` ports (`query(...) -> EvidenceBatch` containing `QueryRecord` with exact query text, backend, clickable URL, result IDs, and explicit `EvidenceGap` on missing links/Collector outage).
- Every live adapter enforces query-load bounds (max time window, max series/rows, concurrency bulkhead, per-incident query budget, circuit breaker).

## Tasks
- [x] Write `infra/collector/otel-collector-config.yaml` with `otlp` (gRPC/HTTP) and `prometheus` receivers; `memory_limiter`, `resource`, `transform` (normalizing legacy & current Istio/OTel semconv), `batch`, and `tail_sampling` (keeping error/5xx/429/slow traces, routed by `trace_id`); exporters to Prometheus/remote-write, Loki (`otlphttp`/loki), and Tempo (`otlp`).
- [x] Write minimal reproducible `infra/prometheus/prometheus.yml` (enabling exemplars & remote-write receiver / out-of-order ingestion for historical fixture timestamps), `infra/loki/loki-config.yaml`, and `infra/tempo/tempo-config.yaml`.
- [x] Implement `app/adapters/telemetry/otel_replayer.py` with idempotent replay watermarks/dedup keys, bounded retry spool, and degraded-mode detection for Collector outage (90s), broken `traceparent`, split tail sampler, and dropped exemplars.
- [x] Implement `PrometheusMetricsAdapter`, `LokiLogAdapter`, and `TempoTraceAdapter` using `httpx`, persisting exact `PromQL`/`LogQL`/`TraceQL` query text in `QueryRecord`, enforcing query-rate bounds, and returning `EvidenceGap` (never silent empty success) on backend failure or missing joins.
- [x] Implement `app/adapters/telemetry/correlator.py` joining metrics, logs, and traces by `trace_id`, `x-request-id`, exemplars, and normalized labels, treating orphan `CLIENT` spans (missing downstream `SERVER` span) as explicit attribution evidence.
- [x] Write `tests/contract/test_telemetry_ports.py` verifying identical logical `EvidenceBatch` contract across both `Fixture*Adapter` (mocked/fixture) and `Live*Adapter` (mocked HTTP transport for Prom/Loki/Tempo + real Collector config validation), plus circuit-breaker opening & gap reporting.

## Done when
- `pytest tests/contract/test_telemetry_ports.py` passes `100%`
- `mypy app/adapters/telemetry` and `ruff check app/adapters/telemetry` exit `0`
- Collector/Prom/Loki/Tempo YAML configs parse cleanly and pass `docker compose config` (and smoke ingestion test when Docker is running)

## Tests
- Broken `traceparent` -> join failure recorded as `EvidenceGap`, orphan `CLIENT` span preserved.
- Backend HTTP 503/timeout -> circuit breaker opens, returns degraded gap without crashing caller.
- Query budget exceeded -> bounded error/gap returned instead of flooding backend.

## Handled elsewhere
- Core `R1`/`R8` SLO math: `B01`
- Platform's own R13 OTel spans/metrics emission: `B12`

> **Purpose:** Implement R13 self-observability: platform OTel spans/metrics/logs, platform own SLO, dead-man's switch, 3 firing/clearing alerts, and `/metrics` + `/alerts` routes.
> **Who may edit:** Claiming agent (`feat/B12-self-observability-alerts`).
> **When to read:** After `B06`, `B07`, and `B10` merge (Lane C).

# B12: R13 Self-Observability, Platform SLO & 3 Alerts

Priority: P0 | Estimate: 75m | Needs: B06, B07, B10 | Contract: none | Requirements: REQ-021, REQ-026

## Goal
Instrument the platform itself with OpenTelemetry traces (per stage, tool call, LLM call), metrics, and structured logs; track the platform's own SLO and dead-man's switch; and implement the 3 mandatory R13 alerts (`burn_threshold`, `worker_stall_queue_age`, `self_heal_conflict`) with firing/clearing evidence.

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (Part 2: `GET /metrics`, `GET /alerts`)
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-021`)
- [docs/inputs/problem-statement.pdf](../../inputs/problem-statement.pdf) §§14B, 18 (R13)

## Owns
- `app/adapters/telemetry/self_observability.py` (OTel tracer/meter setup, stage/tool/LLM span wrappers, platform SLO evaluator, dead-man's switch, 3-alert state machine with firing & clearing timestamps/evidence)
- `app/api/routes/observability.py` (`GET /metrics` Prometheus exposition, `GET /alerts` returning 3 alerts + dead-man's switch + degraded backend/LLM flags)
- `tests/integration/test_self_observability.py`

## Interface
- `GET /metrics` exposes Prometheus text format metrics for API latency/errors, worker queue age, stage durations, and LLM calls.
- `GET /alerts` returns `{ platform_slo, dead_mans_switch, degraded_modes, alerts: [{ id, name, state: "firing"|"cleared", condition, window, recovery, fired_at, cleared_at, evidence }] }`.

## Tasks
- [x] Implement `app/adapters/telemetry/self_observability.py` emitting OTel spans for each of the 8 stages, tool calls, and LLM calls, plus structured JSON logs with `trace_id`/`incident_id`.
- [x] Implement platform own SLO tracker and dead-man's switch (detects stale worker/collector heartbeat).
- [x] Implement the 3 mandatory R13 alerts (`burn_threshold`, `worker_stall_queue_age`, `self_heal_conflict`) with explicit condition, window, recovery rule, and recorded firing/clearing transitions.
- [x] Implement `app/api/routes/observability.py` (`GET /metrics`, `GET /alerts`) and write `tests/integration/test_self_observability.py`.

## Done when
- `uv run pytest tests/architecture tests/integration/test_self_observability.py` passes `100%`
- `uv run mypy app extensions` and `uv run ruff check app extensions tests` exit `0`

## Tests
- Each of the 3 alerts transitions `cleared -> firing -> cleared` with recorded evidence when triggered and resolved.
- Degraded flags appear in `GET /alerts` when telemetry backend or LLM adapter is unavailable.

## Handled elsewhere
- OTel Collector, Prometheus, Loki, Tempo stack: `B07`
- Chaos failover verification: `T03`

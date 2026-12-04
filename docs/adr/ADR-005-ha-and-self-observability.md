# ADR-005: High Availability Replicas & R13 Self-Observability

- **Status:** Accepted
- **Date:** 2026-12-04
- **Context:** The incident commander itself must remain available during single-replica or dependency failures and expose its own SLO, dead-man's switch, and alerts (`REQ-021`, `REQ-025`).
- **Decision:**
  - Deploy 2 stateless FastAPI replicas (`api-1`, `api-2`) behind HAProxy (`infra/haproxy/haproxy.cfg`) using `option httpchk GET /health/ready`, which returns `503 DEPENDENCY_UNAVAILABLE` if PostgreSQL is unreachable.
  - Run `DurableWorker` (`python -m app.worker`) as a separate process upserting `worker_heartbeats`.
  - `app/adapters/telemetry/self_observability.py` (`SelfObservabilityRegistry`) tracks stage/tool/LLM spans, platform SLO, dead-man's switch, degraded mode flags, and the 3 mandatory R13 alerts (`burn_threshold`, `worker_stall_queue_age`, `self_heal_conflict`), exposed via `GET /metrics` and `GET /alerts`.
- **Consequences:** HAProxy routes around unhealthy API replicas automatically, and platform degradation is immediately visible to operators.

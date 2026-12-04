# Technical Documentation — CHA-BAGAN OPS AI

> **Scope:** P0 MVP (`R1–R17`, Scenarios `A–R` + 10 variants, §19 Architecture & Testing).
> **Ground Truth:** Written from verified code, ADRs (`docs/adr/`), C4 diagrams (`docs/c4/`), and observed checks on `dev`.

---

## 1. System Overview & Hexagonal Architecture

CHA-BAGAN OPS AI is an autonomous SLO-driven incident detection, attribution, bounded remediation, and verification platform for the Kolapata Pay service topology (`8` core services, `22`-service Scenario O support).

### Layer Boundaries (`app/`)
- **`app/core/` (Pure Domain Core):** Zero third-party framework, DB, HTTP, LLM, Git, or telemetry imports (enforced by build-failing AST test `tests/architecture/test_hexagonal_boundaries.py`).
  - `domain/`: Frozen dataclasses (`Incident`, `SLOConfig`, `Attribution`, `BlastRadius`, `RemediationPlan`, `RemediationAction`, `TrajectoryStep`), §9 10-status `IncidentStateMachine`, and exact `Decimal` / UTC-to-BST (`UTC+06:00`) helpers.
  - `ports/`: 10 hexagonal `Protocol` interfaces (`MetricsQuery`, `LogQuery`, `TraceQuery`, `ChangeEvent`, `Remediation`, `Reasoning`, `Notification`, `AuditStore`, `Clock`, `IncidentCommand`).
  - `policies/`: Strategy/Specification SLI exclusions, 4-tier paired burn-rate ladder (`1h+5m @ 14.4x`, `6h+30m @ 6x`, `24h+2h @ 3x`, `72h+6h @ 1x`), 8-link `SafetyChain`, recovery ladder (`retry_with_backoff -> escalate`), and R16 5 external guardrails.
  - `stages/`: Pipes & Filters pipeline (`observe`, `observe_72h`, `correlate_blast`, `decide`, `remediate_saga`, `verify`, `agent_loop`, `learning`).
  - `events/`: Immutable `DomainEvent` records for CQRS event replay.
- **`app/adapters/`:**
  - `fixtures/`: Appendix A / §17 / §21 compact, corrected, and advanced fixture loader (`load_scenario_bundle`).
  - `telemetry/`: OTel Collector emitter, Prometheus/Loki/Tempo live query adapters (`R7`, `R9`), and R13 self-observability (`self_observability.py`).
  - `changes/`: 4-source `ChangeEvent` adapters (`git`, `gitops`, `k8s_audit`, `feature_flag`).
  - `reasoning/`: Swappable `RulesReasoningAdapter`, `GeminiReasoningAdapter` (with E05-A DLP + circuit breaker), and `FaultReasoningAdapter` (`fixtures/agentic/llm-faults.json`).
  - `git_remediation/`: Bare-Git PR/CI/sync Saga adapter (`git_saga.py`).
  - `storage/`: PostgreSQL 16 (`psycopg3` + Alembic), gap-free `audit_sequence_state` `AuditStore`, `outbox_jobs` lease store, `privacy_sanitizer.py`, and AES-256-GCM `crypto.py`.
- **`app/api/` & `app/worker/`:**
  - `app/api/`: FastAPI driving HTTP adapter (`api-1`, `api-2` behind HAProxy) with 6-role server-side RBAC, exact §12 5-step validation order, `/health/live`, `/health/ready`, `/metrics`, `/alerts`, `/replay`, `/agent/control`, `/learning/calibration`, and all 14 §11 mandated endpoints at `/`.
  - `app/worker/`: Standalone `python -m app.worker` process executing `FOR UPDATE SKIP LOCKED` outbox leases with `lease_token` fencing and crash recovery.
- **`app/bootstrap/container.py`:** Config-only composition root wiring ports to adapters from `config/adapters.yaml` and environment variables.
- **`web/`:** React 19 + TypeScript (`strict: true`) + Tailwind CSS + shadcn/ui GitHub theme (`#0969da` / `#0d1117` semantic tokens in `web/src/index.css`) with TanStack Query and live API client (`VITE_USE_MOCKS=false` default).

---

## 2. Key Engineering Decisions (ADRs & C4)

- [ADR-001](adr/ADR-001-hexagonal-architecture.md): Hexagonal architecture & strict `app/core/` import boundary.
- [ADR-002](adr/ADR-002-postgresql-audit-seq-and-outbox.md): PostgreSQL transactional `audit_seq` & `outbox_jobs` lease fencing.
- [ADR-003](adr/ADR-003-safety-chain-and-git-saga.md): 8-link SafetyChain & compensable Git PR/CI/sync Saga.
- [ADR-004](adr/ADR-004-bounded-agent-guardrails-and-dlp.md): Bounded `AgentLoop` (`L0–L3`), R16 5 guardrails & E05-A DLP.
- [ADR-005](adr/ADR-005-ha-and-self-observability.md): HAProxy dual-API failover & R13 self-observability.
- C4 Diagrams: [c4-context.md](c4/c4-context.md) and [c4-container.md](c4/c4-container.md).

---

## 3. Verified Quality & Test Results (Observed on `dev`)

- **Static Analysis & Type Checking:**
  - `uv run mypy app extensions`: `Success: no issues found in 92 source files`.
  - `uv run ruff check app extensions tests`: `All checks passed!`.
  - `pnpm --dir web exec tsc --noEmit`, `pnpm --dir web lint`, `pnpm --dir web build`: exit `0` (zero hard-coded hex colors in `web/src/features/`).
- **Automated Test Suites (without external DB):**
  - `uv run pytest tests/architecture tests/unit tests/scenarios tests/replay` + non-DB contract tests: `99 passed` (architecture boundaries, SLI/SLO & 72h evaluator, blast radius, safety chain, guardrails, privacy sanitizer, attribution & bounded agent loop, learning calibration & PIR, Scenarios `A–R` & 10 advanced variants, CQRS event replay).
  - `pnpm --dir web test`: `7` test files, `17` tests passed (theme, shell/BST/RBAC, overview & service map, incidents & evidence, plans & verification, agent control/health/learning, scenario lab/notifications/extensions).
- **DB-Backed Contract, Integration & Chaos Suites (`tests/contract/`, `tests/integration/`, `tests/chaos/`):**
  - Require `DATABASE_URL` / `POSTGRES_URL` pointing to migrated PostgreSQL 16 (verified by Agent 1 in `B06`/`B09`/`B10`/`B12`/`B14`/`T03` against Neon PostgreSQL; skipped/errored in isolated clone when `DATABASE_URL` is unset).

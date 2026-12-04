# CHA-BAGAN OPS AI

Autonomous SLO-driven incident detection, root-cause attribution, bounded AI reasoning, Git-native remediation Saga, and verification platform for **Kolapata Pay**.

---

## 1. Architecture & Key Capabilities (`R1–R17`)

- **Hexagonal Architecture (§19):** Pure domain core ([app/core/](app/core/)) with 10 `Protocol` ports ([app/core/ports/](app/core/ports/)) and zero third-party framework/DB/LLM imports, enforced by [tests/architecture/test_hexagonal_boundaries.py](tests/architecture/test_hexagonal_boundaries.py).
- **SLI / SLO & 72h Burn-Rate Engine (`R1`, `R8`):** Exact `Decimal` SLI (`success / eligible`), configurable exclusions & counterfactuals, 4-tier paired burn-rate ladder (`1h+5m @ 14.4x`, `6h+30m @ 6x`, `24h+2h @ 3x`, `72h+6h @ 1x`), 72h counter-reset & scrape-gap detection, and per-merchant SLI.
- **Root-Cause Attribution & Bounded Agent (`R2`, `R10`, `R15`, `R16`):** Swappable `ReasoningPort` adapters (`rules`, `gemini` with E05-A DLP + circuit breaker, `fault` replaying `fixtures/agentic/llm-faults.json`), 4-source `ChangeEvent` search (`git`, `gitops`, `k8s_audit`, `feature_flag`), `Observe -> Plan -> Act -> Reflect` loop with `L0–L3` autonomy, kill switch, and 5 code-enforced guardrails (`Input`, `Tool`, `Output`, `Policy`, `Budget`).
- **Safety Chain, Git Saga & Verification (`R4–R6`, `R11–R12`):** 8-link `SafetyChain`, compensable Git PR/CI/sync Saga, standalone durable Postgres worker (`python -m app.worker`), `idempotency_key` replay, and independent `cause_removed` vs `symptom_resolved` verification (including Case M metastable retry-storm handling).
- **HA & Self-Observability (`R7`, `R9`, `R13`, `R17`):** Dual FastAPI replicas behind HAProxy (`/health/live`, `/health/ready`), OTel Collector + Prometheus/Loki/Tempo adapters, platform SLO, dead-man's switch, and 3 firing/clearing alerts.
- **Operator UI (`web/`):** React 19 + TypeScript + Tailwind CSS + shadcn/ui GitHub theme (`#0969da` / `#0d1117` tokens) with BST (`UTC+06:00`) timestamps and 6-role switcher (`sre`, `platform_engineer`, `service_owner`, `engineering_manager`, `viewer`, `security_reviewer`).

---

## 2. Quick Start (Clean Workstation Reproduction)

### Prerequisites
- Python `3.12+` with `uv`
- Node `24 LTS` with `pnpm`
- Docker / Docker Compose (for PostgreSQL 16, OTel Collector, Prometheus, Loki, Tempo, HAProxy, Git sandbox)

### 1. Configure Environment
```bash
cp .env.example .env
# Set DATABASE_URL / POSTGRES_URL and GEMINI_API_KEY in .env
```

### 2. Install Dependencies
```bash
uv sync --all-extras
pnpm --dir web install
```

### 3. Start Infrastructure & Run Migrations
```bash
docker compose -f infra/compose/docker-compose.yml up -d db collector metrics logs traces git lb
uv run alembic upgrade head
```

### 4. Run Backend, Worker & Frontend
```bash
uv run uvicorn app.api.main:app --port 8001 --reload
uv run python -m app.worker
pnpm --dir web dev
```

---

## 3. Verification Commands

```bash
# Architecture, unit, scenario (A-R + 10 variants), and event-replay tests
uv run pytest tests/architecture tests/unit tests/scenarios tests/replay

# Typecheck & lint (Python)
uv run mypy app extensions
uv run ruff check app extensions tests

# Frontend typecheck, lint, unit tests, and production build
pnpm --dir web exec tsc --noEmit
pnpm --dir web lint
pnpm --dir web test
pnpm --dir web build

# DB-backed contract, integration, and chaos suites (requires DATABASE_URL)
uv run pytest tests/contract tests/integration tests/chaos
```

---

## 4. Documentation Index

- [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) — Requirements traceability (`REQ-001`–`REQ-026`, `EXT-001`–`EXT-010`)
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Stack, hexagonal rules, 6-role RBAC, §19 patterns
- [docs/API_REFERENCE.md](docs/API_REFERENCE.md) — Mandated §11–§12 and operational HTTP contracts
- [docs/DB_SCHEMA.md](docs/DB_SCHEMA.md) — Approved PostgreSQL 16 schema
- [docs/TECHNICAL_DOCUMENTATION.md](docs/TECHNICAL_DOCUMENTATION.md) — System architecture & verified test summary
- [docs/SECURITY_SELF_ASSESSMENT.md](docs/SECURITY_SELF_ASSESSMENT.md) — RBAC, R16 guardrails & E05-A DLP assessment
- [docs/adr/](docs/adr/) & [docs/c4/](docs/c4/) — 5 ADRs and C4 Context/Container diagrams

# Implementation Plan & Live Task Board (`docs/IMPLEMENTATION_PLAN.md`)

> **Purpose:** Master execution board, dependency graph, 4-lane schedule, and append-only Deviation Log.
> **Who may edit:** Lead planner (structure/chunks); any agent may edit ONLY its own row's `Status` / `Owner` directly on `dev`, or append to the Deviation Log.
> **When to read:** Before claiming any chunk, after merging any PR, and whenever checking dependencies.

## 1. Deadline & Claim Rules

- **Hard Deadline:** `2026-12-05 10:30 UTC+06:00` (~18.5h left from `2026-12-04 16:00 UTC+06:00`).
- **Targets (hours before deadline):**
  - `T-17.5h` (`17:00 Dec 4`): Wave 1 bootstrap, contracts, and `DB_SCHEMA.md` approved (`H01`).
  - `T-13.5h` (`21:00 Dec 4`): Walking skeleton deployed (Collector -> Postgres -> API x2 behind HAProxy -> Worker -> UI shell).
  - `T-7.5h` (`03:00 Dec 5`): All `P0` chunks (`R1–R17`, `A–R`, `§19`) merged to `dev`.
  - `T-4.0h` (`06:30 Dec 5`): All `P1` (`E01–E05`) and `P2` (`Telegram` if green) merged to `dev`.
  - `T-1.0h` (`09:30 Dec 5`): Final regression, freeze commit recorded, README/docs verified, demo rehearsed.
- **Status Codes:**
  - `[ ]` Open (claimable when every `Needs` ID is `[x]`).
  - `[~]` Claimed (`Owner` = `@handle`; push WIP within 45 min or human may release).
  - `[!]` Blocked (cite `Q-###` in Owner/Notes; return when answered).
  - `[x]` Squash-merged into `dev` with all checks green. (An open PR is NOT `[x]`.)
- **Dependencies:** `Needs` = hard merge prerequisite. `Contract` = frozen interface only (start immediately using mocks / port fakes; remove mocks in `F06` or `B14`).
- **Publish Stages:**
  - **Publish A (live):** `H01–H05`, `S00–S02`, `B01`, `B03`, `B04`, `B05`, `B07`, `F01a`, `F01b`, `T01`.
  - **Publish B (after `H01` `DB_SCHEMA.md` approval):** `DB_SCHEMA.md`, `PRODUCT_BRIEF.md`, `B02`, `B06`, `B08`, `B09`, `B10`, `B11`, `B12`, `B14`, `F02`, `F03`, `F04`, `F05`, `F06`.
  - **Publish C (immediately after B):** `B15`, `B16`, `B17`, `B18`, `T02`, `T03`, `T04`, `R01`, `R02`, `R03`, plus submission outlines.

## 2. Human Tasks

| Status | ID | Title | Pri | Needs | Contract | Est | Lane | Owner | Chunk file |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [x] | H01 | Review and approve `docs/DB_SCHEMA.md` (unblocks Publish B & DB chunks) | P0 | none | none | By T-17.5h | HUMAN | @aditya | `docs/DB_SCHEMA.md` |
| [x] | H02 | Confirm `.env` `GEMINI_API_KEY`, install Docker on demo workstation, distribute keys out-of-band | P0 | none | none | By T-16.5h | HUMAN | @human | `docs/OPEN_QUESTIONS.md` |
| [ ] | H03 | Confirm GitHub branch protection (`main` protected, `dev` integration) & organizer Q-010 answers | P0 | none | none | By T-14h | HUMAN | @human | `docs/OPEN_QUESTIONS.md` |
| [x] | H04 | Provide throwaway Telegram bot token & demo chat alias (optional P2, no code) | P2 | none | none | By T-6h | HUMAN | @aditya | `docs/OPEN_QUESTIONS.md` |
| [ ] | H05 | Final `dev -> main` merge at freeze, record frozen commit hash for judges, live demo | P0 | R03 | none | By T-1h | HUMAN | @human | — |

## 3. Shared Chunks

| Status | ID | Title | Pri | Needs | Contract | Est | Lane | Owner | Chunk file |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [x] | S00 | Repo bootstrap, pyproject/pnpm, CI workflows, Compose skeleton & architecture boundary test | P0 | none | none | 45m | Lane C | @rohan | `docs/plan/shared/S00-bootstrap-ci-compose.md` |
| [x] | S01 | Pure domain models, 10 mandatory hexagonal ports, error/validation types & shared TS contracts | P0 | S00 | none | 60m | Lane A | @rohan | `docs/plan/shared/S01-domain-contracts-ports.md` |
| [x] | S02 | Official fixtures downloader (`Q-004`), compact/corrected/advanced parser & schema validator | P0 | S00 | S01 | 60m | Lane B | @rohan | `docs/plan/shared/S02-fixtures-loader-validator.md` |

## 4. Backend & Infrastructure Chunks

| Status | ID | Title | Pri | Needs | Contract | Est | Lane | Owner | Chunk file |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [x] | B01 | Pure SLI/SLO engine, 4-tier burn-rate ladder, exclusions, counterfactuals & R8 72h evaluator | P0 | S01 | S02 | 90m | Lane A | @rohan | `docs/plan/backend/B01-sli-slo-engine.md` |
| [x] | B02 | PostgreSQL connection, Alembic migrations, AuditStore, repositories, outbox & AES-256-GCM helper | P0 | S01, H01 | none | 90m | Lane A | @agent-1 | `docs/plan/backend/B02-postgres-audit-outbox.md` |
| [x] | B03 | Pure blast-radius traversal, retry amplification & severity engine (`R3`) | P0 | S01 | none | 60m | Lane A | @rohan | `docs/plan/backend/B03-blast-radius-severity-engine.md` |
| [x] | B04 | Safety Chain of Responsibility, recovery ladder, Saga orchestrator & §9 State Machine (`R4`, `R11`, `R12`) | P0 | S01 | none | 90m | Lane A | @rohan | `docs/plan/backend/B04-safety-chain-ladder-state-machine.md` |
| [x] | B05 | R16 5 external guardrails (Input/Tool/Output/Policy/Budget) & E05-A `sanitize_for_purpose` boundary | P0 | S01 | none | 75m | Lane B | @rohan | `docs/plan/backend/B05-guardrails-privacy-boundary.md` |
| [x] | B06 | FastAPI driving adapter: mandated GET/PATCH routes, RBAC, 5-step validator, health probes & HAProxy (`R17`) | P0 | B01, B02, B03 | none | 90m | Lane C | @agent-1 | `docs/plan/backend/B06-fastapi-api-rbac-haproxy.md` |
| [x] | B07 | Real OpenTelemetry Collector contrib, Prometheus, Loki, Tempo & live query adapters (`R7`, `R9`) | P0 | S00 | S01 | 90m | Lane C | @rohan | `docs/plan/backend/B07-otel-collector-telemetry-stack.md` |
| [x] | B08 | R2/R10/R15 Reasoning adapters (Gemini, deterministic rules, `llm-faults.json`) & bounded agent loop | P0 | S01, B05 | S02 | 90m | Lane B | @agent-2 | `docs/plan/backend/B08-reasoning-adapters-bounded-agent.md` |
| [x] | B09 | 4-source `ChangeEvent` adapters & local Git/PR/CI/sync-controller remediation Saga adapters (`R10`, `R11`) | P0 | B04, B07 | none | 90m | Lane C | @agent-1 | `docs/plan/backend/B09-change-sources-and-git-saga-adapters.md` |
| [x] | B10 | Standalone durable Worker process, Action/Approval/Verification/Closure APIs & idempotency (`R5`, `R6`, `R12`, `R17`) | P0 | B02, B04, B06, B09 | none | 90m | Lane A | @agent-1 | `docs/plan/backend/B10-worker-actions-verification-closure.md` |
| [x] | B11 | R14 Learning, calibration metrics, correction reuse & post-incident review generator | P0 | B02, B08 | none | 60m | Lane B | @agent-2 | `docs/plan/backend/B11-learning-calibration-reviews.md` |
| [x] | B12 | R13 Self-observability OTel instrumentation, own SLO, dead-man's switch & 3 firing/clearing alerts | P0 | B06, B07, B10 | none | 75m | Lane C | @agent-1 | `docs/plan/backend/B12-self-observability-alerts.md` |
| [x] | B14 | Composition root live adapter swap, `POST /replay` + `POST /agent/control` & E2E backend wiring | P0 | B08, B10, B11, B12 | none | 60m | Lane B | @agent-1 | `docs/plan/backend/B14-composition-root-replay-control.md` |
| [x] | B15 | P1 Extensions `E01` (SimPy Digital Twin + bounded AI parameter-synthesis gating, `Q-011`) & `E02` (Checkpoints + Progressive Remediation) | P1 | B10, B14 | none | 90m | Lane A | @agent-2 | `docs/plan/backend/B15-ext-e01-twin-e02-checkpoints.md` |
| [x] | B16 | P1 Extensions `E03` (Tabular Q-Learning RL) & `E04` (Flower Federated Learning 3-client FedAvg) | P1 | B11, B15 | none | 90m | Lane B | @agent-2 | `docs/plan/backend/B16-ext-e03-rl-e04-federation.md` |
| [x] | B17 | P1 Extension `E05` (Besu 4-validator QBFT, `AuditAnchor`, `ApprovalReceipt`, `ModelRegistry` & DLP verify) | P1 | B02, B05, B14 | none | 90m | Lane C | @agent-1 | `docs/plan/backend/B17-ext-e05-blockchain-privacy.md` |
| [x] | B18 | P2 Optional Telegram notify-only adapter (`TG01–TG12`, built ONLY after `G5` & `E01–E05` verified) | P2 | B14, T02, T03 | none | 75m | Lane C | @agent-1 | `docs/plan/backend/B18-p2-telegram-notifier.md` |

## 5. Frontend Chunks (`web/`)

| Status | ID | Title | Pri | Needs | Contract | Est | Lane | Owner | Chunk file |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [x] | F01a | Vite + React + TypeScript + Tailwind + shadcn/ui shell, role switcher, BST time & mock API client | P0 | S00 | S01 | 75m | Lane D | @rohan | `docs/plan/frontend/F01a-web-foundation-shell.md` |
| [x] | F01b | Apply official shadcn GitHub theme (`https://shadcnthemes.com/themes/github`) using semantic tokens | P0 | F01a | none | 30m | Lane D | @agent-2 | `docs/plan/frontend/F01b-shadcn-github-theme.md` |
| [x] | F02 | Operations Overview (SLI, counterfactuals, 4 paired burn tiers, live SLO edit) & Service Dependency Map | P0 | F01b | B01, B03, B06 | 90m | Lane D | @agent-2 | `docs/plan/frontend/F02-overview-and-service-map.md` |
| [x] | F03 | Incident Detail (attribution diff, 4 change sources, clickable PromQL/LogQL/TraceQL evidence, override/NEEDS_REVIEW) | P0 | F01b | B08, B09 | 75m | Lane D | @agent-2 | `docs/plan/frontend/F03-incident-detail-evidence.md` |
| [x] | F04 | Plans & Approvals (ordered ladder, safety gates, Git PR/CI/sync Saga, idempotent action execution & refusal alerts) | P0 | F01b | B04, B10 | 75m | Lane D | @agent-2 | `docs/plan/frontend/F04-plans-approvals-verification.md` |
| [x] | F05 | Agent Control (L0–L3, kill switch, trajectory replay), Platform Health (3 alerts) & Learning/Audit (JSONL export, PIR) | P0 | F01b | B11, B12, B14 | 75m | Lane D | @agent-2 | `docs/plan/frontend/F05-agent-control-health-audit.md` |
| [x] | F06 | Scenario Lab (`A–R`), live API integration (remove `VITE_USE_MOCKS` default), Notifications & Extension panels | P0 | F02, F03, F04, F05, B14 | none | 90m | Lane D | @agent-2 | `docs/plan/frontend/F06-scenario-lab-live-wiring.md` |

## 6. Testing & Release Chunks

| Status | ID | Title | Pri | Needs | Contract | Est | Lane | Owner | Chunk file |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [x] | T01 | Spec test suite (pending markers for unbuilt features): mandated §11–§12 API, validation order & `A–H` fixtures | P0 | S00 | S01, S02 | 75m | Lane B | @rohan | `docs/plan/testing/T01-spec-tests-mandated-api-and-scenarios.md` |
| [x] | T02 | Full `A–R` + §17 errata + advanced variants + §19 port-contract & event-replay verification suite | P0 | B14, F06, T01 | none | 90m | Lane A | @agent-2 | `docs/plan/testing/T02-scenarios-a-to-r-and-variants.md` |
| [x] | T03 | Mandatory §19 Chaos & HA Failover suite (kill API replica, Worker, OTel Collector, LLM mid-incident) | P0 | B12, B14 | none | 75m | Lane C | @agent-1 | `docs/plan/testing/T03-chaos-and-ha-failover.md` |
| [x] | T04 | `X01–X07` P1 extension integration proofs & `TG01–TG12` P2 tests (if B18 built) | P1 | B15, B16, B17, T02 | none | 60m | Lane B | @agent-2 | `docs/plan/testing/T04-extension-integration-suite.md` |
| [x] | R01 | 5 ADRs (`docs/adr/`) + C4 Context & Container diagrams (`docs/c4/`) | P0 | B14 | none | 60m | Lane A | @agent-1 | `docs/plan/release/R01-adrs-and-c4-diagrams.md` |
| [x] | R02 | `docs/TECHNICAL_DOCUMENTATION.md` & `docs/SECURITY_SELF_ASSESSMENT.md` (written from verified code & test output) | P0 | T02, T03 | none | 60m | Lane B | @agent-2 | `docs/plan/release/R02-tech-and-security-docs.md` |
| [x] | R03 | Root `README.md`, `.env.example`, clean workstation reproduction check & freeze readiness (`§15`) | P0 | T02, T03, R01, R02 | none | 60m | Lane D | @agent-2 | `docs/plan/release/R03-readme-and-freeze-check.md` |

## 7. Lane Queues & Capacity vs Time Left (18.5h remaining as of 16:00 Dec 4)

**Critical Path:** `S00 -> S01 -> B01/B04 + H01 -> B02 -> B06 -> B10 -> B14 -> F06 -> T02/T03 -> R03 -> H05` (~12.5h serial sum; fits comfortably inside 18.5h with 6h buffer for debugging and P1 extensions).

| Lane | Ordered Queue (P0 first, then P1/P2) | P0 Est | P1+P2 Est | Total Est | Status vs 18.5h Left |
| --- | --- | --- | --- | --- | --- |
| **Lane A (Domain & Persistence)** | `S01` -> `B01` -> `B03` -> `B04` -> *(after H01)* `B02` -> `B10` -> `T02` -> `R01` -> *(P1)* `B15` | 8.5h | 1.5h | 10.0h | On track (+8.5h buffer) |
| **Lane B (AI, Guardrails, QA)** | `S02` -> `B05` -> `T01` -> `B08` -> `B11` -> `B14` -> `R02` -> *(P1)* `B16` -> `T04` | 7.5h | 2.5h | 10.0h | On track (+8.5h buffer) |
| **Lane C (Infra, Telemetry, Git, HA)** | `S00` -> `B07` -> `B06` -> `B09` -> `B12` -> `T03` -> *(P1)* `B17` -> *(P2 last)* `B18` | 7.75h | 2.75h | 10.5h | On track (+8.0h buffer) |
| **Lane D (Frontend & Release)** | `F01a` -> `F01b` -> `F02` -> `F03` -> `F04` -> `F05` -> `F06` -> `R03` | 9.5h | 0h | 9.5h | On track (+9.0h buffer) |

## 8. Deviation Log (Append-Only)

| Timestamp (UTC+6) | Chunk / Actor | Deviation & Justification |
| --- | --- | --- |
| 2026-12-04 16:00 | Lead Planner | Consolidated Master Plan's suggested 5-person split into 4 parallel builder lanes (`Q-001`) + independent tester verification on `dev`. |
| 2026-12-04 19:30 | B15 / @aditya | Added `Q-011` bounded P1 fallback under `B15` (`extensions.twin.ai_parameter_synthesis`, default `false`): for non-dev failures where rollback/predefined actions do not apply, AI may propose R16-validated numeric tuning only on SimPy Twin-modeled knobs (`PASS` -> mandatory human approval even at `L3`; `RISK`/`INCONCLUSIVE` -> escalate to human dev). Requires small P1 follow-up tweaks to already-merged `B04` (`decide.py` skip `roll_back` when `change_event` empty; `safety_chain.py` enforce approval on `ai_synthesized` at `L3`), `B05` (`guardrails.py` allow read-only `simulate_plan` when `E01` enabled), and `config/extensions.yaml` when `B15` is built; zero P0 or `DB_SCHEMA.md` changes. |

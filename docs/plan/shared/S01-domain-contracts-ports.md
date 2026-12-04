> **Purpose:** Define pure Python domain entities, enums, §12 error codes, all 10 mandatory hexagonal ports, and matching TypeScript contract interfaces for frontend mock/live parity.
> **Who may edit:** Claiming agent (`feat/S01-domain-contracts-ports`).
> **When to read:** Immediately after `S00` merges (Lane A).

# S01: Pure Domain Models, 10 Mandatory Ports & Shared TS Contracts

Priority: P0 | Estimate: 60m | Needs: S00 | Contract: none | Requirements: REQ-001, REQ-002, REQ-011, REQ-012, REQ-013, REQ-014, REQ-026

## Goal
Freeze all pure domain data structures, 10 mandatory hexagonal `Protocol` interfaces, §10/§12 record/error shapes, and matching TypeScript types so Backend (`B01–B14`) and Frontend (`F01a–F05`) build in parallel without drift.

## Read first
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) §§3, 5, 6
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (all sections)
- [docs/inputs/problem-statement.pdf](../../inputs/problem-statement.pdf) §§3, 8, 9, 10, 11, 12, 19, 20
- [docs/inputs/master-plan.md](../../inputs/master-plan.md) §§3.3, 4.2, 4.3

## Owns
- `app/core/domain/enums.py`
- `app/core/domain/models.py`
- `app/core/domain/errors.py`
- `app/core/events/types.py`
- `app/core/ports/telemetry.py` (`MetricsQuery`, `LogQuery`, `TraceQuery`)
- `app/core/ports/changes.py` (`ChangeEventPort`)
- `app/core/ports/remediation.py` (`RemediationPort`)
- `app/core/ports/reasoning.py` (`ReasoningPort`)
- `app/core/ports/storage.py` (`AuditStore`, `NotificationPort`, `Clock`, `IncidentCommand`)
- `app/core/ports/__init__.py`, `app/core/domain/__init__.py`
- `web/src/lib/contracts.ts`
- `tests/unit/test_domain_models.py`

## Interface
- Pure dataclasses/enums (no `pydantic`, no third-party imports):
  - `IncidentStatus` (exact 10 statuses from PS §9: `DETECTED`, `ATTRIBUTING`, `ATTRIBUTED`, `NEEDS_REVIEW`, `PLANNING`, `AWAITING_APPROVAL`, `EXECUTING`, `VERIFYING`, `RESOLVED`, `ESCALATED`).
  - `DecisionState` (`UNCONFIRMED`, `CONFIRMED`, `OVERRIDDEN`, `DECLINED`).
  - `Severity` (`SEV-1`, `SEV-2`, `SEV-3`, `UNATTRIBUTED`).
  - `Role` (`sre`, `platform_engineer`, `service_owner`, `engineering_manager`, `viewer`, `security_reviewer`).
  - `AutonomyLevel` (`L0`, `L1`, `L2`, `L3`).
  - `LadderLevel` (`retry_with_backoff`, `refresh`, `circuit_break`, `fall_back`, `roll_back`, `quarantine`, `escalate`).
  - `IdempotencyClass` (`idempotent`, `non_idempotent`, `irreversible`).
  - `HistoryEventType` (all 13 PS §9 types + `incident_reopened`, `action_compensated`, `guardrail_triggered`, `kill_switch_activated`, `correction_recorded`).
  - All 10 mandatory `Protocol` ports: `MetricsQuery`, `LogQuery`, `TraceQuery`, `ChangeEventPort`, `RemediationPort`, `ReasoningPort`, `NotificationPort`, `AuditStore`, `Clock`, `IncidentCommand`.
  - Domain error classes mapping 1:1 to §12 `ErrorCode` (`INVALID_INPUT`, `NOT_FOUND`, `FORBIDDEN`, `APPROVAL_REQUIRED`, `INVALID_STATE_TRANSITION`, `RECENT_HUMAN_CHANGE`, `SELF_HEAL_CONFLICT`, `VERIFICATION_REQUIRED`, `DEPENDENCY_UNAVAILABLE`).

## Tasks
- [x] Implement `app/core/domain/enums.py` with every enum from PS §§3, 6, 9, 19, 20 and 6 roles (`Q-007`).
- [x] Implement `app/core/domain/models.py` with pure frozen/structured dataclasses for `ServiceNode`, `RequestObservation`, `MetricSeries`, `LogLine`, `TraceSpan`, `QueryRecord`, `ConfigRevision`, `SLOConfig`, `SLOResult`, `Incident`, `Attribution`, `BlastRadius`, `RemediationPlan`, `RemediationAction`, `ApprovalRecord`, `VerificationRecord`, `TrajectoryStep`, `EvidenceGap`, `OperatorCorrection`. Include UTC normalization helper (`to_utc`, `to_bst_iso`) using stdlib `zoneinfo`/`timezone`.
- [x] Implement `app/core/domain/errors.py` with typed domain exceptions carrying `(code, message, detail, http_status)`.
- [x] Implement `app/core/events/types.py` with `DomainEvent` covering all minimum PS §9 event types and stage metadata.
- [x] Implement all 10 mandatory `Protocol` ports in `app/core/ports/` with explicit typed inputs, outputs, and `EvidenceBatch` / `EvidenceGap` return wrappers.
- [ ] Author `web/src/lib/contracts.ts` mirroring every API DTO, enum, and error shape in `docs/API_REFERENCE.md` (zero `any`).
- [ ] Write `tests/unit/test_domain_models.py` testing UTC/BST conversions, distinct identity equality (`fx-rates-service` vs `fx-rates-cache`), nonfinite float rejection, and error serialization.

## Done when
- `pytest tests/architecture/test_hexagonal_boundaries.py tests/unit/test_domain_models.py` passes `100%`
- `mypy app/core` exits `0`
- `ruff check app/core tests/unit/test_domain_models.py` exits `0`

## Tests
- Timestamp offset normalization (`2026-12-03T02:01:00+06:00` -> UTC `2026-12-02T20:01:00Z` -> BST `+06:00`).
- Entity identity inequality for identical values on `fx-rates-service` vs `fx-rates-cache`.
- Every `DomainError` exposes non-empty `error`, `message`, `detail`.

## Handled elsewhere
- State machine transition validation & safety chain: `B04`
- SLI/SLO math engine: `B01`
- Postgres schema & adapters: `B02`

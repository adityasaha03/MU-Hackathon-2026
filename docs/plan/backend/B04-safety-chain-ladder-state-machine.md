> **Purpose:** Implement §9 10-status State Machine, R4 ordered Recovery Ladder, Chain of Responsibility Safety Gate, and R11/R12 Git-Saga & Verification Hold domain logic.
> **Who may edit:** Claiming agent (`feat/B04-safety-chain-ladder-state-machine`).
> **When to read:** After `S01` merges (Lane A).

# B04: Safety Chain, Recovery Ladder, Saga & §9 State Machine

Priority: P0 | Estimate: 90m | Needs: S01 | Contract: none | Requirements: REQ-007, REQ-009, REQ-012, REQ-019, REQ-020, REQ-023, REQ-026

## Goal
Make illegal §9 incident transitions impossible by construction, build the ordered recovery ladder (`retry -> refresh -> circuit-break -> fall back -> roll back -> quarantine -> escalate`), enforce the 8-link Chain of Responsibility safety gate in pure Python, and model R11 Saga compensations + R12 independent `cause_removed` / `symptom_resolved` verification.

## Read first
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-007`, `REQ-009`, `REQ-012`, `REQ-019`, `REQ-020`)
- [docs/inputs/problem-statement.pdf](../../inputs/problem-statement.pdf) §§6, 9, 13 (Cases F, G, H), 18 (R11, R12), 19 (Fig. 10), 20 (Table L0–L3), 21 (Case M)
- [docs/inputs/master-plan.md](../../inputs/master-plan.md) §§4.3, 5 (R4, R11, R12)

## Owns
- `app/core/domain/state_machine.py`
- `app/core/policies/safety_chain.py`
- `app/core/policies/recovery_ladder.py`
- `app/core/stages/decide.py`
- `app/core/stages/remediate_saga.py`
- `app/core/stages/verify.py`
- `tests/unit/test_state_machine.py`
- `tests/unit/test_safety_chain.py`
- `tests/unit/test_verification_hold.py`

## Interface
- `IncidentStateMachine.transition(incident, target_status, context) -> TransitionResult` enforcing every §9 rule (including `RESOLVED` ONLY from `VERIFYING` with verified recovery + closure record, `RESOLVED -> ATTRIBUTING` reopen preserving closure, `ESCALATED -> PLANNING` resume).
- `SafetyChain.evaluate(action, incident, target_revision, controller_state, autonomy_level, approval, clock_now) -> SafetyVerdict` (Chain of Responsibility: `human_recency -> emergency -> self_heal_ownership -> sync_window -> idempotency -> blast_radius -> autonomy_level -> approval`).
- `build_recovery_plan(attribution, blast_radius, policy) -> RemediationPlan` (ordered least-to-most invasive, never starts with "restart failing caller", always attaches `idempotency_class`, `reversibility`, `blast_radius`).
- `verify_recovery(before_slo, after_slo, cause_removed, hold_seconds, coverage_pct, retry_metrics) -> VerificationOutcome` (detects metastable storm Case M: `cause_removed=True, symptom_resolved=False` -> held load-shedding step, no loop).

## Tasks
- [x] Implement `app/core/domain/state_machine.py` covering all 10 §9 statuses and illegal-transition refusals (`VERIFICATION_REQUIRED`, `INVALID_STATE_TRANSITION`), keeping `processing_status` separate from `decision_status`.
- [x] Implement `app/core/policies/safety_chain.py` as composable Chain of Responsibility handlers in exact §19 order (`human_recency` <=30 min -> `emergency` declared pattern/change-record ID, NOT bare word `"hotfix"` -> `self_heal_ownership` -> `sync_window` -> `idempotency` -> `blast_radius` -> `autonomy_level` L0–L3 -> `approval`). Every refusal returns `(guard_name, code, message, detail, evidence)`.
- [x] Implement `app/core/policies/recovery_ladder.py` & `app/core/stages/decide.py` enforcing ladder order, `idempotency_class`, and `reversibility` on every action.
- [ ] Implement `app/core/stages/remediate_saga.py` modeling R11 Saga steps (`safety_checkpoint -> revert_pr -> approval_ci -> merge_sync -> verify`) with reverse-order compensation commands (`close_pr`, `compensating_pr`) and Flux 10-minute silent regression / Argo sync-window prediction.
- [ ] Implement `app/core/stages/verify.py` separating `cause_removed` from `symptom_resolved`, checking hold period + coverage, and detecting Case M metastable retry storms.
- [ ] Write complete unit test suites for all legal/illegal state transitions, all 8 safety guards (Cases F, G, H, L0–L3), Saga compensation order, and Case M verification hold.

## Done when
- `pytest tests/architecture tests/unit/test_state_machine.py tests/unit/test_safety_chain.py tests/unit/test_verification_hold.py` passes `100%`
- `mypy app/core` and `ruff check app/core` exit `0`

## Tests
- Closing incident in `EXECUTING` or when `symptom_resolved=False` -> `VERIFICATION_REQUIRED` refusal.
- Commit by human 22m earlier with `"hotfix: ..."` (`is_emergency=false`) -> still held by `human_recency` guard (`RECENT_HUMAN_CHANGE`).
- GitOps self-heal enabled -> direct write refused (`SELF_HEAL_CONFLICT`), routed to Git PR Saga.
- Case M: `cause_removed=True`, `symptom_resolved=False`, retries still high -> proposes held load-shedding step, zero rollback loop.

## Handled elsewhere
- Real Git PR / simulated cluster adapters: `B09`
- Persistent worker execution & API endpoints: `B10`

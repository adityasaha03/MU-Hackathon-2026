> **Purpose:** Build the standalone durable Worker process (`python -m app.worker`), `IncidentCommand` execution, and the remaining §11 mandated write APIs (`plans`, `approvals`, `actions`, `verification`, `closure`) with durable idempotency.
> **Who may edit:** Claiming agent (`feat/B10-worker-actions-verification-closure`).
> **When to read:** After `B02`, `B04`, `B06`, and `B09` merge (Lane A).

# B10: Standalone Worker, Plans, Approvals, Actions, Verification & Closure

Priority: P0 | Estimate: 90m | Needs: B02, B04, B06, B09 | Contract: none | Requirements: REQ-007, REQ-008, REQ-009, REQ-012, REQ-013, REQ-020, REQ-025, REQ-026

## Goal
Implement the standalone durable Worker process leasing `outbox_jobs` from PostgreSQL and expose `POST /incidents/{id}/plans`, `POST /incidents/{id}/approvals`, `POST /incidents/{id}/actions`, `POST /incidents/{id}/verification`, and `POST /incidents/{id}/closure` with strict §9/§12 safety & idempotency enforcement.

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (Part 1 §§8–12)
- [docs/DB_SCHEMA.md](../../DB_SCHEMA.md) (`incident_plans`, `approvals`, `actions`, `verifications`, `outbox_jobs`)
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-007`, `REQ-008`, `REQ-009`, `REQ-020`, `REQ-025`)

## Owns
- `app/worker/main.py` (standalone durable worker loop: lease `outbox_jobs`, renew heartbeat, execute `Remediation` Saga, reconcile uncertain completions, update `actions` + `history_events`, record worker heartbeat for `/health/ready`)
- `app/api/routes/lifecycle.py` (`POST /incidents/{id}/plans`, `POST /incidents/{id}/approvals`, `POST /incidents/{id}/actions`, `POST /incidents/{id}/verification`, `POST /incidents/{id}/closure`)
- `tests/integration/test_worker_and_lifecycle_api.py`

## Interface
- Implements `IncidentCommand` port and wires `B04` (`SafetyChain`, `IncidentStateMachine`, `verify_recovery`), `B02` (`outbox`, `AuditStore`, repositories), and `B09` (`git_saga`).
- `POST /incidents/{id}/actions`: returns `202` on first enqueue, `200` with `replayed: true` & `original_outcome` on duplicate `idempotency_key` (even if status already advanced to `VERIFYING`/`RESOLVED`), and `409` + `action_refused` event on safety gate refusal (including PS §12 worked failing body).

## Tasks
- [x] Implement `app/api/routes/lifecycle.py` for `plans` (`201`), `approvals` (`200`, `args_digest` check, reapproval on edit), `actions` (`202` queued / `200` replay / `409` safety refusal recording `action_refused`), `verification` (`200`, Case M metastable storm detection), and `closure` (`200` -> `RESOLVED` / `409 VERIFICATION_REQUIRED` recording refusal).
- [x] Implement `app/worker/main.py` polling `outbox_jobs` with `lease_token` fencing, executing `Remediation` Saga steps, reconciling uncertain external completions, and emitting `worker_heartbeat`.
- [x] Write `tests/integration/test_worker_and_lifecycle_api.py` covering PS §12 worked failing `POST /incidents/{id}/actions` (`409`), idempotent replay after `RESOLVED` (`200`), Case M verification hold, and `409 VERIFICATION_REQUIRED` on premature closure; unskip all remaining `tests/contract/test_mandated_api.py` tests.

## Done when
- `uv run pytest tests/architecture tests/contract/test_mandated_api.py tests/integration/test_worker_and_lifecycle_api.py` passes `100%` (0 skipped in `test_mandated_api.py`)
- `uv run mypy app extensions` and `uv run ruff check app extensions tests` exit `0`
- `python -m app.worker` starts cleanly and processes queued `outbox_jobs`

## Tests
- PS §12 worked failing action payload returns `409` and appends `action_refused` to `history_events`.
- Replaying `idempotency_key` after incident reaches `RESOLVED` returns `200` with `replayed: true` and `action_replayed` event without re-running Saga.
- Closing an incident before `cause_removed && symptom_resolved` returns `409 VERIFICATION_REQUIRED`.

## Handled elsewhere
- Pure state machine & safety chain: `B04`
- Git PR/CI/sync Saga adapter: `B09`
- P1 progressive checkpoints (`E02`): `B15`

> **Purpose:** Implement the 4-source `ChangeEvent` adapters (Git, GitOps sync, K8s audit, feature flags), `GET /revisions`, `POST /incidents/{id}/attribution`, and local Git/PR/CI/sync-controller remediation Saga adapters (`R10`, `R11`).
> **Who may edit:** Claiming agent (`feat/B09-change-sources-and-git-saga-adapters`).
> **When to read:** After `B04` and `B07` merge (Lane C).

# B09: 4-Source ChangeEvents, Attribution Route & Git-PR Saga Adapters

Priority: P0 | Estimate: 90m | Needs: B04, B07 | Contract: none | Requirements: REQ-005, REQ-018, REQ-019, REQ-026

## Goal
Implement the `ChangeEvent` port across all 4 sources (`git`, `gitops`, `k8s_audit`, `feature_flag`), expose `GET /revisions` and `POST /incidents/{id}/attribution`, and implement the `Remediation` port using the local bare Git repo + PR/CI/sync-controller sandbox for compensable R11 Sagas.

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (Part 1 §§6, 13)
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-005`, `REQ-018`, `REQ-019`)
- [docs/inputs/problem-statement.pdf](../../inputs/problem-statement.pdf) §§12, 18 (R10, R11), 21 (Case G)

## Owns
- `app/adapters/changes/multi_source.py` (`ChangeEvent` port querying Git, GitOps sync, K8s audit, feature flags, separating author/merger/bot/SA/effective_sync_time, and reporting `sources_searched` even when empty/unavailable)
- `app/adapters/remediation/git_saga.py` (`Remediation` port: creates safety checkpoint, opens revert PR on local bare Git sandbox, checks CI/approval, merges & triggers sync, and runs reverse compensations `close_pr` / `compensating_pr`)
- `infra/git-sandbox/` (local bare Git repo + lightweight PR/CI/sync-controller simulator service in `compose.yml`)
- `app/api/routes/attribution_revisions.py` (`GET /revisions`, `POST /incidents/{id}/attribution`)
- `tests/contract/test_change_and_remediation_ports.py`
- `tests/integration/test_git_saga.py`

## Interface
- Implements `ChangeEvent` and `Remediation` ports from `app/core/ports/`.
- `POST /incidents/{id}/attribution` matches PS §12 worked body (`object_kind`, `object_name`, `field`, `previous_value`, `current_value`, `change_event`, `actor`, `ruled_out`) plus `{ action: "decline", ... }` -> `NEEDS_REVIEW`.

## Tasks
- [x] Implement `app/adapters/changes/multi_source.py` searching all 4 sources (`git`, `gitops`, `k8s_audit`, `feature_flag`), separating `author`, `merger`, `bot`, `service_account`, `effective_sync_time`, and `change_record_id`.
- [x] Implement `infra/git-sandbox/` local bare Git repo + PR/CI/sync-controller sandbox service and wire into `compose.yml`.
- [x] Implement `app/adapters/remediation/git_saga.py` with field-level revert conflict resolution preserving concurrent human edits, reapproval check on diff/version change, Flux 10-min silent regression / Argo sync-window prediction, and reverse-order Saga compensations.
- [x] Implement `app/api/routes/attribution_revisions.py` (`GET /revisions`, `POST /incidents/{id}/attribution`) with §12 validation and `AuditStore` event recording (`cause_attributed` / `cause_declined`).
- [x] Write `tests/contract/test_change_and_remediation_ports.py` and `tests/integration/test_git_saga.py` verifying 4-source `sources_searched`, field-level merge preserving human edits, and Saga compensation on CI/sync failure.

## Done when
- `uv run pytest tests/architecture tests/contract/test_change_and_remediation_ports.py tests/integration/test_git_saga.py` passes `100%`
- `uv run mypy app extensions` and `uv run ruff check app extensions tests` exit `0`

## Tests
- `GET /revisions` always returns `sources_searched: ["git", "gitops", "k8s_audit", "feature_flag"]` even if one source is empty/unavailable.
- Revert PR preserves concurrent human edit to an unrelated field in the same YAML manifest.
- Failed CI or sync step triggers reverse Saga compensation (`close_pr`) and records audit events.

## Handled elsewhere
- Pure Saga state machine & safety chain: `B04`
- Worker execution of remediation plans: `B10`

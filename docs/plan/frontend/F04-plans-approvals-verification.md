> **Purpose:** Build the Plans, Approvals, Safety Gate, Git-PR Saga, Idempotent Action Execution & Verification Hold views (`R4`, `R5`, `R6`, `R11`, `R12`).
> **Who may edit:** Claiming agent (`feat/F04-plans-approvals-verification`).
> **When to read:** After `F01b` merges (Lane D; uses `Contract` mocks until `F06` wires live API).

# F04: Plans, Approvals, Saga Execution & Verification Hold

Priority: P0 | Estimate: 75m | Needs: F01b | Contract: B04, B10 | Requirements: REQ-007, REQ-008, REQ-009, REQ-019, REQ-020, REQ-026

## Goal
Implement the Plans & Approvals and Verification views showing the ordered recovery ladder, 8-link safety-chain gate verdicts, Git PR/CI/sync Saga progress, idempotent action execution with `409` safety refusal alerts, and independent `cause_removed` vs `symptom_resolved` verification hold (including Case M metastable storm banner).

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (Part 1 §§8–12)
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-007`, `REQ-008`, `REQ-009`, `REQ-019`, `REQ-020`)

## Owns
- `web/src/features/plans/PlansApprovalsPage.tsx`
- `web/src/features/verification/VerificationPage.tsx`
- `web/src/app/App.tsx` (replace `/plans` and `/verification` placeholders)
- `web/tests/plans-and-verification.test.tsx`

## Interface
- Consumes `POST /incidents/{id}/plans`, `POST /incidents/{id}/approvals`, `POST /incidents/{id}/actions`, `POST /incidents/{id}/verification`, and `POST /incidents/{id}/closure`.
- Renders §12 `409` refusals (`RECENT_HUMAN_CHANGE`, `SELF_HEAL_CONFLICT`, `APPROVAL_REQUIRED`, `VERIFICATION_REQUIRED`) as structured alerts with `guard_name`, `message`, and `detail`.

## Tasks
- [x] Implement `PlansApprovalsPage.tsx` displaying ordered ladder steps, `idempotency_class`, `reversibility`, `blast_radius`, 8-link safety gate badges, Git PR/CI/sync Saga timeline, approve/edit/reject controls, and idempotent execute button (`idempotency_key` + `replayed` badge).
- [x] Implement `VerificationPage.tsx` displaying independent `cause_removed` and `symptom_resolved` booleans, hold timer/coverage, Case M metastable retry-storm alert (held load-shedding step), and `POST /incidents/{id}/closure` button (disabled/refused until verified).
- [x] Wire routes in `web/src/app/App.tsx` and write `web/tests/plans-and-verification.test.tsx`.

## Done when
- `pnpm --dir web exec tsc --noEmit`, `pnpm --dir web lint`, `pnpm --dir web test`, and `pnpm --dir web build` exit `0`
- Zero hard-coded hex/RGB colors in `web/src/features/`

## Tests
- Executing an action that returns `409 SELF_HEAL_CONFLICT` renders the refusal alert clearly without crashing.
- `VerificationPage` displays `cause_removed=true` and `symptom_resolved=false` separately and highlights metastable storm detection.

## Handled elsewhere
- Backend lifecycle & worker execution: `B10`
- Removing `VITE_USE_MOCKS` default: `F06`

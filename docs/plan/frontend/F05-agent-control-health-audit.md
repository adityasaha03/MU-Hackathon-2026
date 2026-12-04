> **Purpose:** Build Agent Control (`L0–L3`, kill switch, step-by-step trajectory replay), Platform Health (`R13` 3 alerts + dead-man's switch), and Learning & Audit (calibration, corrections, PIR, JSONL export).
> **Who may edit:** Claiming agent (`feat/F05-agent-control-health-audit`).
> **When to read:** After `F01b` merges (Lane D; uses `Contract` mocks until `F06` wires live API).

# F05: Agent Control, Platform Health & Learning/Audit

Priority: P0 | Estimate: 75m | Needs: F01b | Contract: B11, B12, B14 | Requirements: REQ-012, REQ-021, REQ-022, REQ-023, REQ-024, REQ-026

## Goal
Implement the Agent Control (`L0–L3` autonomy, global `L0` kill switch, trajectory replay), Platform Health (platform SLO, dead-man's switch, 3 R13 alerts, degraded banners), and Learning & Audit (calibration metrics with denominators, correction history, PIR generator, JSONL audit export) pages.

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (Part 1 §14, Part 2 `/agent/control`, `/alerts`, `/learning/calibration`, `/post-incident-review`)
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-012`, `REQ-021`, `REQ-022`, `REQ-023`, `REQ-024`)

## Owns
- `web/src/features/agent-control/AgentControlPage.tsx`
- `web/src/features/platform-health/PlatformHealthPage.tsx`
- `web/src/features/learning-audit/LearningAuditPage.tsx`
- `web/src/app/App.tsx` (replace `/agent-control`, `/platform-health`, `/learning-audit` placeholders)
- `web/tests/control-health-audit.test.tsx`

## Interface
- Consumes `POST /agent/control`, `GET /alerts`, `GET /learning/calibration`, `POST /incidents/{id}/post-incident-review`, and `GET /history/{entity_id}`.

## Tasks
- [x] Implement `AgentControlPage.tsx` with `L0–L3` selector, prominent Kill Switch (`command="kill_switch"`), take-over/resume controls, and step-by-step trajectory inspector (`input_digest`, `reasoning_summary`, `tool`, `args`, `guard_decisions`, `tokens`, `duration_ms`).
- [x] Implement `PlatformHealthPage.tsx` displaying platform own SLO, dead-man's switch status, all 3 R13 alerts (`burn_threshold`, `worker_stall_queue_age`, `self_heal_conflict`) with firing/clearing timestamps, and active degraded-mode flags.
- [x] Implement `LearningAuditPage.tsx` showing calibration metrics with explicit `num / den` denominators, stored operator corrections, PIR generation trigger/viewer, and client-side JSONL download of `history_events`.
- [x] Wire routes in `web/src/app/App.tsx` and write `web/tests/control-health-audit.test.tsx`.

## Done when
- `pnpm --dir web exec tsc --noEmit`, `pnpm --dir web lint`, `pnpm --dir web test`, and `pnpm --dir web build` exit `0`
- Zero hard-coded hex/RGB colors in `web/src/features/`

## Tests
- Clicking Kill Switch dispatches `command="kill_switch"` and updates UI autonomy indicator to `L0`.
- Calibration cards display explicit `numerator / denominator` counts.

## Handled elsewhere
- Backend endpoints: `B11`, `B12`, `B14`
- Removing `VITE_USE_MOCKS` default: `F06`

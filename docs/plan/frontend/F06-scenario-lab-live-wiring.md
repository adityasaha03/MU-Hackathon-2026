> **Purpose:** Build Scenario Lab (`A–R` replay runner), Notifications & P1 Extension panels (`E01–E05`), and switch `web/` from `VITE_USE_MOCKS=true` default to live FastAPI backend wiring.
> **Who may edit:** Claiming agent (`feat/F06-scenario-lab-live-wiring`).
> **When to read:** After `F02`, `F03`, `F04`, `F05`, and `B14` merge (Lane D).

# F06: Scenario Lab (`A–R`), Notifications, Extensions & Live API Wiring

Priority: P0 | Estimate: 90m | Needs: F02, F03, F04, F05, B14 | Contract: none | Requirements: REQ-015, REQ-026, EXT-001..EXT-009

## Goal
Implement the Scenario Lab (`A–R` replay), Notifications outbox/test panel, and P1 Extension read-only/verification panels (`E01–E05`), remove `VITE_USE_MOCKS=true` as the default in `web/`, and verify live end-to-end integration against the FastAPI + HAProxy backend.

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (Part 2 `/replay`, `/twin-runs`, `/checkpoints`, `/learning/rl`, `/learning/federation`, `/audit/*`, `/security/events`, `/notifications`)
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) §§4, 5

## Owns
- `web/src/features/scenario-lab/ScenarioLabPage.tsx`
- `web/src/features/notifications/NotificationsPage.tsx`
- `web/src/features/extensions/ExtensionsPage.tsx`
- `web/src/lib/api-client.ts` (default `VITE_USE_MOCKS=false`, live `GET /events?after={seq}` polling + `401`/`403`/`503` handling)
- `web/src/app/App.tsx` (replace `/scenario-lab`, `/notifications`, `/extensions` placeholders)
- `web/tests/scenario-lab-and-live.test.tsx`

## Interface
- `ScenarioLabPage.tsx` calls `POST /replay` for Scenarios `A–R` with adapter selector (`rules` | `gemini` | `fault`) and labels synthetic/fixture runs clearly.
- `ExtensionsPage.tsx` renders P1 `E01–E05` panels gracefully (showing "Extension disabled / pending" if `404`/`501` when P1 flags are off, and `security_reviewer`-only `GET /security/events` tab).

## Tasks
- [x] Implement `ScenarioLabPage.tsx` supporting Scenarios `A–R`, mode (`fixture` | `otel_live`), reasoning adapter (`rules` | `gemini` | `fault`), and run comparison.
- [x] Implement `NotificationsPage.tsx` (`GET /notifications`, `POST /notifications/test`) and `ExtensionsPage.tsx` (`E01` twin runs, `E02` checkpoints, `E03` RL, `E04` federation, `E05` anchor/receipt/model verify + `security_reviewer` DLP events).
- [x] Update `web/src/lib/api-client.ts` so `VITE_USE_MOCKS` defaults to `false` (keep mock mode opt-in for isolated unit tests) and wire incremental `GET /events?after={seq}` polling.
- [x] Write `web/tests/scenario-lab-and-live.test.tsx` and verify live integration with running FastAPI backend.

## Done when
- `pnpm --dir web exec tsc --noEmit`, `pnpm --dir web lint`, `pnpm --dir web test`, and `pnpm --dir web build` exit `0`
- Zero placeholder routes remain in `web/src/app/App.tsx`
- Live UI works end-to-end against `http://localhost:8000` (HAProxy -> `api-1`/`api-2`)

## Tests
- Scenario Lab triggers `POST /replay` for Scenario A and displays new `run_id` without overwriting prior runs.
- `ExtensionsPage` hides/disables `GET /security/events` for non-`security_reviewer` roles and handles disabled P1 extensions cleanly.

## Handled elsewhere
- Backend `/replay` & composition root: `B14`
- P1 backend extensions: `B15`, `B16`, `B17`
- P2 Telegram notifier: `B18`

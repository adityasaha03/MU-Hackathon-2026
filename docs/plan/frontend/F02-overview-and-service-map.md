> **Purpose:** Build the Operations Overview (honest SLI, exclusions/counterfactuals, 4 paired burn tiers, live `PUT /slo/{service}` edit) and Service Dependency Map (`R1`, `R3`, `R8`).
> **Who may edit:** Claiming agent (`feat/F02-overview-and-service-map`).
> **When to read:** After `F01b` merges (Lane D; uses `Contract` mocks until `F06` wires live API).

# F02: Operations Overview & Service Dependency Map

Priority: P0 | Estimate: 90m | Needs: F01b | Contract: B01, B03, B06 | Requirements: REQ-001, REQ-003, REQ-004, REQ-006, REQ-016, REQ-026

## Goal
Implement the Operations Overview and Service Dependency Map pages using semantic shadcn tokens only, displaying honest edge SLI, exclusion breakdowns & counterfactuals, all 4 paired burn-rate tiers, live SLO configuration editing, and interactive service blast-radius topology.

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (Part 1 §§1–2, Part 2 `PUT /slo/{service}`)
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) §§4, 5
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-001`, `REQ-003`, `REQ-004`, `REQ-006`)

## Owns
- `web/src/features/overview/OverviewPage.tsx`
- `web/src/features/overview/SloEditorDialog.tsx`
- `web/src/features/service-map/ServiceMapPage.tsx`
- `web/src/app/App.tsx` (replace `/overview` and `/service-map` placeholders)
- `web/tests/overview-and-map.test.tsx`

## Interface
- Consumes `GET /services`, `GET /slo`, `PUT /slo/{service}`, and `GET /incidents` via `apiClient` (mock-backed when `VITE_USE_MOCKS=true`).
- Enforces role visibility: `PUT /slo/{service}` edit action enabled only for `platform_engineer` (others see read-only view).

## Tasks
- [x] Implement `OverviewPage.tsx` showing per-service honest SLI (`success / eligible`), exclusion counts & overlaps, counterfactual SLI without each exclusion, canary/shed rates, 30d error budget remaining, and all 4 paired burn tiers (`1h+5m`, `6h+30m`, `24h+2h`, `72h+6h`).
- [x] Implement `SloEditorDialog.tsx` calling `PUT /slo/{service}` (with `platform_engineer` RBAC guard) to update objective/window/exclusions and reflect immediate recomputation.
- [x] Implement `ServiceMapPage.tsx` rendering Kolapata Pay 8-service (and 22-service Scenario O) directed dependency graph, edge-path vs off-path badges, control-plane objects, and blast-radius/retry-amplification overlays.
- [x] Wire routes in `web/src/app/App.tsx` and write `web/tests/overview-and-map.test.tsx` covering loading/empty/error states, 4-tier burn display, and `platform_engineer` SLO edit.

## Done when
- `pnpm --dir web exec tsc --noEmit`, `pnpm --dir web lint`, `pnpm --dir web test`, and `pnpm --dir web build` exit `0`
- Zero hard-coded hex/RGB colors in `web/src/features/`

## Tests
- Rendering `OverviewPage` displays all 4 paired burn tiers and counterfactual SLI values.
- `viewer` role cannot submit `SloEditorDialog`; `platform_engineer` can update `99.9% -> 99%`.

## Handled elsewhere
- Live backend `GET /slo` & `PUT /slo/{service}`: `B06`
- Removing `VITE_USE_MOCKS` default: `F06`

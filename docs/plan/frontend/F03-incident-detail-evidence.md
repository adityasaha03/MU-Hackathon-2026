> **Purpose:** Build the Incident List and Incident Detail views with attribution diff, 4 change-source inspection, clickable PromQL/LogQL/TraceQL evidence, and manual override / `NEEDS_REVIEW` decline controls.
> **Who may edit:** Claiming agent (`feat/F03-incident-detail-evidence`).
> **When to read:** After `F01b` merges (Lane D; uses `Contract` mocks until `F06` wires live API).

# F03: Incident Detail, Attribution Diff & Evidence Explorer

Priority: P0 | Estimate: 75m | Needs: F01b | Contract: B08, B09 | Requirements: REQ-005, REQ-006, REQ-017, REQ-018, REQ-026

## Goal
Implement the Incidents list and Incident Detail workspace displaying blast radius, attribution diff (`object_kind`, `object_name`, `field`, `previous_value -> current_value`, `change_event`), all 4 change sources (`git`, `gitops`, `k8s_audit`, `feature_flag`), clickable metric/log/trace evidence + query gaps, and operator attribution/abstention actions.

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (Part 1 §§3–7, 13)
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-005`, `REQ-017`, `REQ-018`)

## Owns
- `web/src/features/incidents/IncidentsListPage.tsx`
- `web/src/features/incidents/IncidentDetailPage.tsx`
- `web/src/features/incidents/AttributionPanel.tsx`
- `web/src/features/incidents/EvidenceTabs.tsx`
- `web/src/app/App.tsx` (replace `/incidents` and `/incidents/:id` placeholders)
- `web/tests/incidents.test.tsx`

## Interface
- Consumes `GET /incidents`, `GET /incidents/{id}`, `GET /observations`, `GET /revisions`, `POST /incidents/{id}/attribution`, and `PATCH /incidents/{id}`.
- Displays BST (`UTC+06:00`) timestamps via `formatBstTimestamp` and explicit query gaps (`gaps[]`) when any telemetry source is degraded.

## Tasks
- [x] Implement `IncidentsListPage.tsx` with severity (`SEV-1`..`SEV-3`, `UNATTRIBUTED`), status (§9 10-status badges), service filter, and BST timestamps.
- [x] Implement `IncidentDetailPage.tsx` & `AttributionPanel.tsx` showing exact config diff, `ruled_out` alternatives, `NEEDS_REVIEW` missing-evidence prompt, and authorized (`sre`/`platform_engineer`/`service_owner`) override/decline form.
- [x] Implement `EvidenceTabs.tsx` showing linked metrics, logs, traces, `query_records` (exact PromQL/LogQL/TraceQL queries & latency), explicit `gaps`, and all 4 `sources_searched` from `GET /revisions`.
- [x] Wire routes in `web/src/app/App.tsx` and write `web/tests/incidents.test.tsx`.

## Done when
- `pnpm --dir web exec tsc --noEmit`, `pnpm --dir web lint`, `pnpm --dir web test`, and `pnpm --dir web build` exit `0`
- Zero hard-coded hex/RGB colors in `web/src/features/`

## Tests
- Incident Detail renders attribution diff, `ruled_out` list, all 4 `sources_searched`, and explicit `gaps` banner when a telemetry backend has a gap.
- Submitting decline action shows `NEEDS_REVIEW` state.

## Handled elsewhere
- Live `POST /incidents/{id}/attribution` & `GET /revisions`: `B09`
- Removing `VITE_USE_MOCKS` default: `F06`

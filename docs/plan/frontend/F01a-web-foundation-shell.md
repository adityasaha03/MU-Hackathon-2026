> **Purpose:** Bootstrap Vite + React + TypeScript + Tailwind CSS + shadcn/ui operator shell, 6-role demo switcher, BST (UTC+6) time helpers, and typed mock/live API client (`VITE_USE_MOCKS`).
> **Who may edit:** Claiming agent (`feat/F01a-web-foundation-shell`).
> **When to read:** In Wave 1 immediately after `S00` merges (Lane D).

# F01a: Web Foundation, App Shell, Role Switcher & Mock API Client

Priority: P0 | Estimate: 75m | Needs: S00 | Contract: S01 | Requirements: REQ-002, REQ-013, REQ-014, REQ-026

## Goal
Deliver the navigable operator command center shell (`web/`) with strict TypeScript, TanStack Query, shadcn/ui base primitives, 6-role demo switcher, Bangladesh Standard Time (`UTC+06:00`) formatting, and a contract-exact API client switched by `VITE_USE_MOCKS`.

## Read first
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) §§1, 2, 4, 5, 6, 7
- [docs/API_REFERENCE.md](../../API_REFERENCE.md)
- [docs/inputs/master-plan.md](../../inputs/master-plan.md) §6

## Owns
- `web/package.json`, `web/pnpm-lock.yaml`, `web/tsconfig.json`, `web/vite.config.ts`, `web/eslint.config.js`, `web/index.html`
- `web/src/main.tsx`, `web/src/app/App.tsx`, `web/src/app/providers.tsx`, `web/src/app/AppShell.tsx`
- `web/src/components/ui/` (shadcn primitives) and `web/src/components/StateViews.tsx` (Loading / Empty / Error / Degraded banner components)
- `web/src/lib/api-client.ts`, `web/src/lib/mock-data.ts`, `web/src/lib/time.ts`, `web/src/lib/auth-context.tsx`
- `web/src/features/overview/PlaceholderPage.tsx` (temporary route placeholders replaced by `F02–F06`)
- `web/tests/shell.test.tsx`

## Interface
- Consumes TypeScript types from `web/src/lib/contracts.ts` (owned by `S01`; if claiming before `S01` finishes, use local stub types matching `docs/API_REFERENCE.md` and import `contracts.ts` once `S01` merges).
- Provides `useAuth()`, `apiClient`, `formatBstTimestamp(isoUtc)`, `StateBoundary` (handling `loading`, `empty`, `error`, `degraded`, `data`), and semantic-token-only layout (`F01b` drops in the official GitHub theme).

## Tasks
- [x] Initialize `web/` with Vite, React 19, TypeScript (`strict: true`), Tailwind CSS, TanStack Query, React Router, Lucide icons, Vitest + React Testing Library.
- [x] Install shadcn/ui primitives (`button`, `card`, `badge`, `table`, `tabs`, `dialog`, `alert`, `select`, `separator`, `tooltip`, `scroll-area`) using semantic tokens only (no hard-coded hex/RGB colors anywhere in TSX/CSS).
- [x] Implement `web/src/lib/time.ts` converting UTC ISO timestamps to Bangladesh Standard Time (`UTC+06:00`, displaying e.g. `2026-12-03 02:01:00 BST (+06:00)`).
- [x] Implement `web/src/lib/auth-context.tsx` with the 6 seeded roles (`sre`, `platform_engineer`, `service_owner`, `engineering_manager`, `viewer`, `security_reviewer`) calling `POST /auth/switch-role` (or mock equivalent when `VITE_USE_MOCKS=true`) and attaching `Authorization: Bearer <token>`.
- [x] Implement `web/src/lib/api-client.ts` & `web/src/lib/mock-data.ts` covering all 14 mandated §11 endpoints and §12 error parsing (`error`, `message`, `detail`).
- [x] Implement `web/src/app/AppShell.tsx` with sidebar navigation for all views (`Overview`, `Service Map`, `Incidents`, `Plans & Approvals`, `Agent Control`, `Verification`, `Scenario Lab`, `Platform Health`, `Learning & Audit`, `Notifications`, `Extensions`), role badge, active autonomy/kill-switch indicator, and degraded-mode global banner.
- [x] Write `web/tests/shell.test.tsx` verifying role switching, BST formatting, semantic state views, and navigation rendering.

## Done when
- `pnpm --dir web exec tsc --noEmit` exits `0`
- `pnpm --dir web lint` exits `0`
- `pnpm --dir web test` passes `100%`
- `pnpm --dir web build` exits `0`

## Tests
- UTC `2026-12-02T20:01:00Z` formats as `2026-12-03 02:01:00 BST (+06:00)`.
- Role switcher switches between `viewer` and `platform_engineer` and updates auth header.
- Degraded banner renders clearly when API returns `503 DEPENDENCY_UNAVAILABLE`.

## Handled elsewhere
- Official GitHub shadcn theme CSS tokens: `F01b`
- Feature panels: `F02`, `F03`, `F04`, `F05`, `F06`

> **Purpose:** Apply the exact approved shadcn/ui theme (`https://shadcnthemes.com/themes/github`) using semantic CSS variables only (`Q-002`).
> **Who may edit:** Claiming agent (`feat/F01b-shadcn-github-theme`).
> **When to read:** Immediately after `F01a` merges (Lane D).

# F01b: Apply Official shadcn GitHub Theme (`Q-002`)

Priority: P0 | Estimate: 30m | Needs: F01a | Contract: none | Requirements: REQ-026

## Goal
Apply the official `https://shadcnthemes.com/themes/github` light and dark semantic CSS tokens to `web/` without altering component business logic or introducing hard-coded colors in feature files.

## Read first
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) §4
- [docs/OPEN_QUESTIONS.md](../../OPEN_QUESTIONS.md) (`Q-002`)

## Owns
- `web/src/index.css`
- `web/components.json`
- `web/src/app/theme-provider.tsx`

## Interface
- Exposes CSS custom properties (`--background`, `--foreground`, `--card`, `--primary`, `--secondary`, `--muted`, `--accent`, `--destructive`, `--border`, `--ring`, `--chart-1..5`) matching `https://shadcnthemes.com/themes/github` and a light/dark theme toggle hook `useTheme()`.

## Tasks
- [x] Fetch/inspect the exact token values from `https://shadcnthemes.com/themes/github` and write them into `web/src/index.css` (both `:root` and `.dark`).
- [x] Configure `web/components.json` (`cssVariables: true`) and implement `web/src/app/theme-provider.tsx`.
- [x] Audit `web/src/` to confirm zero hard-coded hex/RGB colors exist outside `web/src/index.css`.

## Done when
- `pnpm --dir web exec tsc --noEmit` exits `0`
- `pnpm --dir web build` exits `0`
- `web/src/index.css` contains documented tokens from `https://shadcnthemes.com/themes/github` and grep for `#([0-9a-fA-F]{3,8})` in `web/src/features` and `web/src/components` returns zero matches

## Tests
- Theme provider toggles light/dark class on `document.documentElement` without runtime errors.

## Handled elsewhere
- App shell & primitives: `F01a`
- Feature panels: `F02–F06`

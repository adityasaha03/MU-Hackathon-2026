> **Purpose:** Wire the `app/bootstrap/` composition root for config-only live/fixture/rules/gemini/fault adapter swapping, implement `POST /replay` and `POST /agent/control`, and verify end-to-end backend pipeline.
> **Who may edit:** Claiming agent (`feat/B14-composition-root-replay-control`).
> **When to read:** After `B08`, `B10`, `B11`, and `B12` merge (Lane B).

# B14: Composition Root, Live Adapter Swap, `/replay` & `/agent/control`

Priority: P0 | Estimate: 60m | Needs: B08, B10, B11, B12 | Contract: none | Requirements: REQ-015, REQ-023, REQ-026

## Goal
Complete the `app/bootstrap/` composition root so all 10 ports swap cleanly between fixture/rules and live OTel/Postgres/Git/Gemini adapters via config only (zero `app/core/` edits), and expose `POST /replay` and `POST /agent/control` (including `L0` kill switch within 1 step).

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (Part 2: `POST /replay`, `POST /agent/control`)
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) §§3, 8
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-015`, `REQ-023`, `REQ-026`)

## Owns
- `app/bootstrap/container.py` (reads `config/` + env vars to wire all 10 ports to selected adapters)
- `app/api/routes/control.py` (`POST /replay`, `POST /agent/control`)
- `config/adapters.yaml` (adapter selection profiles: `fixture`, `live`, `fault`)
- `tests/integration/test_e2e_composition_and_control.py`

## Interface
- `POST /replay` accepts `{ scenario_id, mode: "fixture" | "otel_live", reasoning_adapter?: "rules" | "gemini" | "fault" }` and runs a new `run_id` without overwriting prior incident history.
- `POST /agent/control` accepts `{ incident_id?, command: "set_autonomy" | "kill_switch" | "take_over" | "resume", autonomy_level?: "L0".."L3", actor, rationale }`.

## Tasks
- [x] Implement `app/bootstrap/container.py` and `config/adapters.yaml` wiring all 10 ports (`MetricsQuery`, `LogQuery`, `TraceQuery`, `ChangeEvent`, `Remediation`, `Reasoning`, `Notification`, `AuditStore`, `Clock`, `IncidentCommand`) by config only.
- [x] Wire `app/api/main.py` and `app/worker/main.py` to use `container.py` and mount all routers (`read`, `health`, `attribution_revisions`, `lifecycle`, `learning`, `observability`, `control`).
- [x] Implement `app/api/routes/control.py` (`POST /replay` preserving prior runs, `POST /agent/control` with `kill_switch` dropping all active incidents to `L0` within 1 step).
- [x] Write `tests/integration/test_e2e_composition_and_control.py` testing config-only adapter swap, `POST /replay` isolation, and `kill_switch`.

## Done when
- `uv run pytest tests/architecture tests/integration/test_e2e_composition_and_control.py` passes `100%`
- `uv run mypy app extensions` and `uv run ruff check app extensions tests` exit `0`

## Tests
- Swapping `reasoning: rules -> fault` via config requires zero edits in `app/core/` or `app/api/`.
- `POST /agent/control` with `command="kill_switch"` drops all active incidents to `L0` within 1 step and records audit event.
- Running `POST /replay` twice with different `scenario_id`s preserves both runs independently.

## Handled elsewhere
- Frontend live wiring (removing `VITE_USE_MOCKS` default): `F06`
- Full `A–R` scenario suite & chaos suite: `T02`, `T03`

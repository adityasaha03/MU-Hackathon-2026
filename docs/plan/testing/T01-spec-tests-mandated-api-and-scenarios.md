> **Purpose:** Build the independent contract & specification test suite directly from the Problem Statement (§§11–13, §17, App. A) so `dev` stays green via `@pytest.mark.xfail` / pending markers for unbuilt routes while guarding every completed chunk.
> **Who may edit:** Claiming agent (`feat/T01-spec-tests-mandated-api-and-scenarios`).
> **When to read:** In Wave 1/2 after `S00` merges (Lane B).

# T01: Spec Test Suite — Mandated §11–§12 API & Baseline A–H Expectations

Priority: P0 | Estimate: 75m | Needs: S00 | Contract: S01, S02 | Requirements: REQ-001–REQ-014, REQ-026

## Goal
Create the specification-driven pytest suite verifying every mandated §11–§12 endpoint, exact §12 worked payloads, 5-step validation order, distinct `409` codes, `200` replay, RBAC enforcement, and baseline `A–H` acceptance invariants. Tests targeting unbuilt API routes carry an explicit `@pytest.mark.skip(reason="pending B06/B10")` or `xfail` marker removed by the owning chunk (`B06`, `B10`, `B14`).

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md)
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md)
- [docs/inputs/problem-statement.pdf](../../inputs/problem-statement.pdf) §§11, 12, 13, 17, App. A

## Owns
- `tests/conftest.py` (test client / fixture bundle loader helpers, per-process isolated test DB hook)
- `tests/contract/test_mandated_api.py`
- `tests/scenarios/test_baseline_a_to_h.py`

## Interface
- Exercises the FastAPI app (when `B06` exists) or pure domain/fixture helpers (`S01`, `S02`) against exact §12 JSON fixtures and §13/§17 acceptance math.

## Tasks
- [x] Create `tests/conftest.py` loading §12 exact worked payloads (`POST /incidents/INC-004/attribution` and failing `POST /incidents/INC-004/actions`) as immutable test fixtures, plus isolated test DB URL (`POSTGRES_TEST_URL`).
- [x] Write `tests/contract/test_mandated_api.py` covering all 14 §11 endpoints, error shape (`error`, `message`, `detail`), 5-step validation order (checking `idempotency` BEFORE `state preconditions` so a replay after `VERIFYING`/`RESOLVED` returns `200`, not `409`), and all 4 distinct `409` reasons (`APPROVAL_REQUIRED`, `INVALID_STATE_TRANSITION`, `RECENT_HUMAN_CHANGE`, `SELF_HEAL_CONFLICT`, `VERIFICATION_REQUIRED`). Mark unbuilt HTTP route tests with `pytest.mark.skip(reason="pending B06/B10")`.
- [x] Write `tests/scenarios/test_baseline_a_to_h.py` asserting exact Problem Statement + §17 errata assertions for Scenarios A–H (including shuffled/renamed ID invariance checks so hard-coded IDs fail immediately).

## Done when
- `pytest tests/contract/test_mandated_api.py tests/scenarios/test_baseline_a_to_h.py` exits `0` (with only explicitly tagged `pending B06/B10` tests skipped, zero unexpected failures)
- `ruff check tests/` exits `0`

## Tests
- Verify §12 worked payloads match Problem Statement character-for-character.
- Verify idempotency-before-state-precondition test assertion exists and is ready for `B10` to unskip.

## Handled elsewhere
- Unskipping & executing against live FastAPI + Postgres + HAProxy: `B06`, `B10`, `B14`, `T02`
- Advanced scenarios `I–R` & chaos: `T02`, `T03`

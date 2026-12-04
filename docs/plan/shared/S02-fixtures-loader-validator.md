> **Purpose:** Fetch the official competition fixtures (`Q-004`), build the Appendix A / §17 / §21 compact+corrected+advanced+agentic parser, and validate record schemas without hard-coding IDs.
> **Who may edit:** Claiming agent (`feat/S02-fixtures-loader-validator`).
> **When to read:** In Wave 1 after `S00` merges (Lane B).

# S02: Official Fixtures Fetcher, Parser & Schema Validator

Priority: P0 | Estimate: 60m | Needs: S00 | Contract: S01 | Requirements: REQ-001, REQ-002, REQ-011, REQ-018, REQ-026

## Goal
Populate `fixtures/` from `https://github.com/rohan9932/pset_final/tree/main/fixtures` (`Q-004`), parse columnar `request_observations` into UTC-normalized domain records (`REQ-00001` namespaced by `run_id`), and implement the `FixtureMetricsAdapter`, `FixtureLogAdapter`, `FixtureTraceAdapter`, and `FixtureChangeAdapter`.

## Read first
- [docs/inputs/problem-statement.pdf](../../inputs/problem-statement.pdf) Appendix A (pp. 35–39), §17 Errata (p. 41), §21 (p. 45)
- [docs/inputs/master-plan.md](../../inputs/master-plan.md) §4.1
- [docs/OPEN_QUESTIONS.md](../../OPEN_QUESTIONS.md) (`Q-004`)

## Owns
- `scripts/fetch_fixtures.py`
- `fixtures/` (official downloaded JSON files + `PROVENANCE.md` recording repo URL, fetch timestamp, SHA-256 digests)
- `app/adapters/fixtures/loader.py`
- `app/adapters/fixtures/adapters.py` (`FixtureMetricsQuery`, `FixtureLogQuery`, `FixtureTraceQuery`, `FixtureChangeEvent`)
- `app/adapters/fixtures/__init__.py`
- `tests/contract/test_fixture_loader.py`

## Interface
- `load_scenario_bundle(scenario_path: Path, run_id: str) -> ScenarioBundle` returning normalized `RequestObservation[]`, `MetricSeries[]`, `LogLine[]`, `TraceSpan[]`, `ConfigRevision[]`, `ServiceTopology`, and `metadata`.
- Implements `MetricsQuery`, `LogQuery`, `TraceQuery`, and `ChangeEventPort` against loaded fixture bundles, honoring query filters and recording `QueryRecord`s.

## Tasks
- [x] Write `scripts/fetch_fixtures.py` (or download via git sparse-checkout / GitHub API) to pull the full `fixtures/` directory from `https://github.com/rohan9932/pset_final/tree/main/fixtures`, verify `index.json`, `scenario-A..H.compact.json`, `corrected/`, `advanced/`, `advanced/variants/`, `agentic/llm-faults.json`, and record SHA-256 checksums in `fixtures/PROVENANCE.md`. (Note: if sandbox blocks network, run the fetch step outside sandbox or document exact command.)
- [x] Inspect Scenario A's `ConfigRevision` in the downloaded fixtures to verify the exact `http1MaxPendingRequests` old/new values (Errata #3) and log the observed values in `tests/contract/test_fixture_loader.py`.
- [x] Implement `app/adapters/fixtures/loader.py`: reconstruct columnar `request_observations` (`id = f"{run_id}:REQ-{n:05d}"`, `timestamp = window.start + offset_seconds` normalized to UTC), preserve raw digest, flag unknown service/object IDs without silent coercion (`REQ-011`).
- [x] Implement `app/adapters/fixtures/adapters.py` providing `FixtureMetricsQuery`, `FixtureLogQuery`, `FixtureTraceQuery`, and `FixtureChangeEvent` (covering all 4 change sources when present in advanced fixtures).
- [x] Write `tests/contract/test_fixture_loader.py` testing: Scenario A count (30,000 rows, 4,260 errors), Scenario D count (32,400 rows), `corrected/` vs baseline parsing, `agentic/llm-faults.json` loading, shuffled/renamed IDs invariance, and unknown identifier preservation.

## Done when
- `fixtures/index.json` and `fixtures/PROVENANCE.md` exist with SHA-256 hashes
- `pytest tests/contract/test_fixture_loader.py` passes `100%`
- `mypy app/adapters/fixtures` and `ruff check app/adapters/fixtures tests/contract/test_fixture_loader.py` exit `0`

## Tests
- Columnar zip + 1-based `REQ-00001` ID derivation + offset timestamp reconstruction.
- Unknown service ID in a synthetic fixture stays marked `unknown` and is never coerced.
- Scenario A & D exact counts verified against loaded fixtures (not hard-coded mocks).

## Handled elsewhere
- Live Prometheus/Loki/Tempo adapters: `B07`
- Postgres persistence of ingested observations: `B02`, `B06`

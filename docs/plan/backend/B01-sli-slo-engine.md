> **Purpose:** Implement pure SLI/SLO calculation engine, configurable exclusion rules with counterfactuals, 4-tier paired-window burn-rate ladder, and R8 72h/reset/gap/latency/merchant/OpenSLO engine.
> **Who may edit:** Claiming agent (`feat/B01-sli-slo-engine`).
> **When to read:** After `S01` merges (Lane A).

# B01: Pure SLI/SLO Engine, Exclusions & R8 72h Evaluator

Priority: P0 | Estimate: 90m | Needs: S01 | Contract: S02 | Requirements: REQ-003, REQ-004, REQ-016

## Goal
Compute honest edge SLIs from both `request_observations` and `metric_series`, track per-rule exclusions/overlaps/counterfactuals, evaluate all 4 paired burn-rate tiers, and support R8 72h 1-minute counters (resets, gaps, latency SLI, per-merchant SLI, low-traffic guard, Occurrences vs Timeslices, OpenSLO/Prometheus export) purely in `app/core/`.

## Read first
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-003`, `REQ-004`, `REQ-016`)
- [docs/inputs/problem-statement.pdf](../../inputs/problem-statement.pdf) §5 (R1), App. A.4–A.5, App. C, §17 #1, #4–#6, #9, #11, §18 (R8)
- [docs/inputs/master-plan.md](../../inputs/master-plan.md) §5 (R1, R8)

## Owns
- `app/core/policies/exclusions.py` (Strategy + Specification exclusion rules + overlap/counterfactuals)
- `app/core/policies/burn_ladder.py` (4-tier paired-window evaluator + Occurrences/Timeslices strategy + OpenSLO/Prometheus exporter)
- `app/core/stages/observe.py` (Stage 2 Observe: both request-row and metric-series paths, 30d budget, R8 72h reset/gap/latency/merchant)
- `tests/unit/test_sli_slo.py`
- `tests/unit/test_burn_rate_ladder.py`
- `tests/unit/test_advanced_slo_72h.py`

## Interface
- Consumes `RequestObservation[]`, `MetricSeries[]`, `SLOConfig`, `ServiceNode[]`.
- Provides `evaluate_observe_stage(requests, metrics, slo_config, topology, clock_now) -> ObserveStageOutput` (raw & eligible SLI, exclusion breakdown + counterfactuals, canary health, shed rate, 4 paired tiers with coverage/assumption labels, 30d budget remaining, latency p99 SLI, per-merchant SLIs, no-data/gap flags).
- Provides `export_openslo_yaml(slo_config) -> str` and `export_prometheus_rules_yaml(slo_config) -> str`.

## Tasks
- [x] Implement Strategy + Specification exclusion rules (`exclude_canary`, `exclude_mesh_rate_limit`, `exclude_retry_attempts`) in `app/core/policies/exclusions.py` computing per-rule removed IDs/counts, overlap matrix, counterfactual SLI if each rule is disabled, plus separate `canary_error_rate` and `shed_rate` (Errata #9).
- [ ] Implement `evaluate_from_requests` and `evaluate_from_metrics` in `app/core/stages/observe.py` using `Decimal` arithmetic (`0` denominator -> `unknown`, never `NaN`). Off-path services (`settlement-service`, `notification-service`, `fx-rates-cache`) return internal health metrics with `edge_sli = None`.
- [x] Implement 4-tier paired-window ladder (`1h+5m @ 14.4x`, `6h+30m @ 6x`, `24h+2h @ 3x`, `72h+6h @ 1x`) in `app/core/policies/burn_ladder.py` requiring both windows burning together, computing coverage %, and labeling 5-minute fixture 1h assumption explicitly (Errata #5: `11.8x` with 55 clean prior minutes).
- [ ] Implement R8 72h 1-minute counter evaluator: counter-reset aware delta (`curr < prev` -> reset), scrape-gap detection (`missing interval` -> `NO_DATA_GAP` alert, never false zero), route `p99` latency SLI (detecting queueing before first 503), per-merchant SLI (`M-1007` 100% failure inside healthy aggregate), low-traffic guard, and `Occurrences` vs `Timeslices` mode.
- [x] Implement validated `export_openslo_yaml` and `export_prometheus_rules_yaml` reflecting dynamic `SLOConfig` changes (e.g. `99.9% -> 99%`).
- [ ] Write thorough unit tests across all 3 test files covering A–D math (Errata #1 & #4), zero denominator, config change `99.9% -> 99%`, resets, gaps, `M-1007`, low-traffic guard, and latency-only breach (Case N).

## Done when
- `pytest tests/architecture tests/unit/test_sli_slo.py tests/unit/test_burn_rate_ladder.py tests/unit/test_advanced_slo_72h.py` passes `100%`
- `mypy app/core` and `ruff check app/core` exit `0`

## Tests
- Case A: `4260 / 30000 = 14.2%`, `142x` short burn, `~1.64%` of 30d budget consumed (`259,200` allowed).
- Case B (Errata #1): `4242` canary + `18/25758` stable -> `0.07%` eligible error (`0.7x` burn, no page); raw `14.2%`; canary health reported.
- Case C: `9000` `mesh_rejected` (`30%` shed) excluded cleanly.
- Case D (Errata #4): `1200/30000 = 4%` user-visible vs `3600/32400 = 11.1%` internal attempts.
- Config change `99.9% -> 99%` recomputes burn rate (`142x -> 14.2x`) on identical stored input.

## Handled elsewhere
- Persisting `SLOConfig` and `SLOResult`: `B02`, `B06`
- Retry amplification ratio calculation & blast radius: `B03`

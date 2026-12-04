> **Purpose:** Implement pure directed-graph blast-radius traversal, retry amplification metrics, and §3/§8 severity assignment (`SEV-1`..`SEV-3`, `UNATTRIBUTED`).
> **Who may edit:** Claiming agent (`feat/B03-blast-radius-severity-engine`).
> **When to read:** After `S01` merges (Lane A).

# B03: Pure Blast Radius, Retry Amplification & Severity Engine (R3)

Priority: P0 | Estimate: 60m | Needs: S01 | Contract: none | Requirements: REQ-001, REQ-006

## Goal
Compute exact affected services/routes/journeys/replicas via directed dependency traversal, calculate both attempts-per-failed-request and overall load amplification (`total / (total - retry)`), and assign explainable severity (`SEV-1`, `SEV-2`, `SEV-3`, `UNATTRIBUTED`) never driven by raw error count alone.

## Read first
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-001`, `REQ-006`)
- [docs/inputs/problem-statement.pdf](../../inputs/problem-statement.pdf) §3, §5 (R3), §8, §13 (Cases D, E), §17 #4, #11, §21 (Cases N, O)
- [docs/inputs/master-plan.md](../../inputs/master-plan.md) §5 (R3)

## Owns
- `app/core/stages/correlate_blast.py` (directed dependency traversal, retry amplification calculator, alert-storm correlation grouping for Case O)
- `app/core/policies/severity.py` (explainable severity rules & exact `fx-rates-service` vs `fx-rates-cache` identity guard)
- `tests/unit/test_blast_radius_severity.py`
- `tests/unit/test_topology.py`

## Interface
- `compute_blast_radius(topology, slo_result, requests, metrics, pod_statuses, attributed_cause) -> BlastRadius`
- `compute_retry_amplification(requests, metrics) -> RetryAmplification` (`internal_attempt_error_rate`, `user_visible_error_rate`, `attempts_per_failed_request`, `load_amplification_factor`, `derived_from_counters`)
- `assign_severity(slo_result, blast_radius, attribution_status, pod_statuses) -> tuple[Severity, str]`
- `correlate_alert_storm(alerts, topology) -> list[IncidentGroup]` (groups 15/22 alerts in Case O into 1 supported upstream incident using dynamic topology).

## Tasks
- [x] Implement directed graph traversal in `app/core/stages/correlate_blast.py` supporting arbitrary topology sizes (8 baseline + 22 services in Case O). Never expand blast radius to unrelated services sharing a namespace, team, or reverse dependency.
- [x] Implement exact identity matching (`fx-rates-service` != `fx-rates-cache`) in `app/core/policies/severity.py`; reject fuzzy name matching.
- [x] Implement `compute_retry_amplification` computing both `attempts_per_failed_request` (`3` in Case D) and `total / (total - retry)` (`32400 / 30000 = 1.08x` in Case D) from `upstream_rq_retry` / `upstream_rq_total` and request rows without double-charging error budget.
- [x] Implement `assign_severity`: `SEV-1` when edge burn tier fires; `SEV-2` when degraded subset (1/6 crashed pod in Case E, canary, single internal dependency, or slow latency subset on 2 routes in Case N); `SEV-3` for anomaly with zero user-visible impact; `UNATTRIBUTED` when evidence insufficient. Include human-readable `severity_reason`.
- [x] Implement Case O alert-storm correlation grouping widespread downstream alerts sharing one proven upstream dependency/cause.
- [x] Write unit tests covering Case D, Case E (1/6 `CrashLoopBackOff` -> `SEV-2` naming exact pod, zero budget burn), Case N (2 slow routes only), Case O (15/22 alerts -> 1 incident), `fx-rates` trap, and high-error-count batch job staying `SEV-3`.

## Done when
- `pytest tests/architecture tests/unit/test_blast_radius_severity.py tests/unit/test_topology.py` passes `100%`
- `mypy app/core` and `ruff check app/core` exit `0`

## Tests
- `settlement-service` logging 500 internal errors -> `SEV-3`, NOT `SEV-1`.
- 1 crashed `payments-api` pod out of 6 Ready -> `SEV-2` naming pod, NOT `SEV-1`.
- Case D amplification: `11.1%` attempt error, `4%` user-visible error, `3` attempts/failed request, `1.08x` load factor.

## Handled elsewhere
- SLI/SLO & burn rate: `B01`
- Attribution (`R2`/`R10`): `B08`, `B09`

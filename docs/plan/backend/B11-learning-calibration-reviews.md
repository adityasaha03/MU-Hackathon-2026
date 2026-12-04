> **Purpose:** Implement R14 calibration metrics (precision, correct-abstention rate, evidence-path validity), operator correction reuse, and real-history post-incident review (PIR) generation.
> **Who may edit:** Claiming agent (`feat/B11-learning-calibration-reviews`).
> **When to read:** After `B02` and `B08` merge (Lane B).

# B11: Learning, Calibration, Correction Reuse & Post-Incident Reviews

Priority: P0 | Estimate: 60m | Needs: B02, B08 | Contract: none | Requirements: REQ-022, REQ-023, REQ-026

## Goal
Deliver R14 learning capabilities: compute calibration metrics with explicit denominators and sample sizes, store and reuse operator corrections so a prior correction visibly changes a subsequent changed-ID incident decision, and generate Post-Incident Reviews (PIRs) strictly from persisted `history_events`.

## Read first
- [docs/API_REFERENCE.md](../../API_REFERENCE.md) (Part 2: `GET /learning/calibration`, `POST /incidents/{id}/post-incident-review`)
- [docs/DB_SCHEMA.md](../../DB_SCHEMA.md) (`operator_corrections`, `post_incident_reviews`, `history_events`)
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-022`)
- [docs/inputs/problem-statement.pdf](../../inputs/problem-statement.pdf) §18 (R14)

## Owns
- `app/core/stages/learning.py` (pure calibration calculator with explicit denominators, correction matching/ranking boost, PIR builder from `HistoryEvent[]`)
- `app/api/routes/learning.py` (`GET /learning/calibration`, `POST /incidents/{id}/post-incident-review`, plus JSONL audit export helper)
- `tests/unit/test_learning_calibration.py`

## Interface
- `GET /learning/calibration` returns `{ attribution_precision: { num, den, value }, correct_abstention_rate: { num, den, value }, evidence_path_validity: { num, den, value }, sample_size, corrections: [...] }`.
- `POST /incidents/{id}/post-incident-review` persists and returns a structured PIR derived solely from `history_events`, `attributions`, `actions`, and `verifications`.

## Tasks
- [x] Implement `app/core/stages/learning.py` computing `attribution_precision`, `correct_abstention_rate`, and `evidence_path_validity` with explicit `{ numerator, denominator, rate }` and `sample_size`.
- [x] Implement operator correction lookup & integration hook for `B08` so an earlier stored correction visibly alters attribution ranking/decision on a later changed-ID incident.
- [x] Implement `POST /incidents/{id}/post-incident-review` generating timeline, root cause, blast radius, actions taken, verification outcome, and follow-up items strictly from real `history_events`.
- [x] Implement `app/api/routes/learning.py` and write `tests/unit/test_learning_calibration.py`.

## Done when
- `uv run pytest tests/architecture tests/unit/test_learning_calibration.py` passes `100%`
- `uv run mypy app extensions` and `uv run ruff check app extensions tests` exit `0`

## Tests
- Prior correction on `DestinationRule/ledger-service` visibly changes attribution on a subsequent incident with a new incident ID.
- Calibration metrics never divide by zero when `denominator == 0` and always return explicit denominators.
- PIR contains zero fabricated timestamps or unrecorded actions.

## Handled elsewhere
- P1 Tabular Q-learning (`E03`) & Federated Learning (`E04`): `B16`

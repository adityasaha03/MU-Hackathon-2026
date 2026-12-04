> **Purpose:** Implement PostgreSQL connection pooling, Alembic migrations, `AuditStore` (`audit_seq` gap-free ordering), repositories, durable `outbox_jobs` lease store, AES-256-GCM restricted payload encryption, and idempotent reference/SLO seeder.
> **Who may edit:** Claiming agent (`feat/B02-postgres-audit-outbox`).
> **When to read:** After `S01` and `H01` (`docs/DB_SCHEMA.md` approved) merge (Lane A).

# B02: PostgreSQL, Alembic, AuditStore, Outbox & AES-256-GCM

Priority: P0 | Estimate: 90m | Needs: S01, H01 | Contract: none | Requirements: REQ-002, REQ-003, REQ-008, REQ-012, REQ-014, REQ-022, REQ-025, REQ-026

## Goal
Implement the PostgreSQL persistence layer matching the approved `docs/DB_SCHEMA.md` (Rev 2) schema, including Alembic migrations, `AuditStore` port adapter with transactional gap-free `audit_seq`, repositories for incidents/SLOs/revisions/corrections, fenced `outbox_jobs` leasing, and AES-256-GCM envelope encryption for `restricted_payloads`.

## Read first
- [docs/DB_SCHEMA.md](../../DB_SCHEMA.md) (entire approved Rev 2 schema & §7 mandatory rules)
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md) §§1, 3, 5, 6
- [docs/REQUIREMENTS.md](../../REQUIREMENTS.md) (`REQ-002`, `REQ-008`, `REQ-012`, `REQ-022`, `REQ-025`)

## Owns
- `alembic.ini`, `migrations/` (initial schema migration matching `docs/DB_SCHEMA.md` + seed script)
- `app/adapters/storage/postgres.py` (asyncpg/psycopg3 pool, transaction context, health probe)
- `app/adapters/storage/audit_store.py` (`AuditStore` port implementation using `audit_sequence_state` + `history_events`)
- `app/adapters/storage/repositories.py` (services, SLO configs + history, observations, incidents, attributions, plans, approvals, actions + idempotency, verifications, trajectories, operator corrections, alerts)
- `app/adapters/storage/outbox.py` (durable `outbox_jobs` enqueue, `SELECT ... FOR UPDATE SKIP LOCKED` lease with `lease_token` fencing, heartbeat, complete/fail)
- `app/adapters/storage/crypto.py` (AES-256-GCM encrypt/decrypt for `restricted_payloads` using `APP_ENCRYPTION_KEY`)
- `app/adapters/storage/seed.py` (idempotent seeder for 6 roles, 8 core Kolapata Pay services, default SLO configs, and baseline synthetic/fixture reference data)
- `tests/integration/test_postgres_audit_outbox.py`

## Interface
- Implements `AuditStore` port from `app/core/ports/` and repository classes consumed by `B06`, `B09`, `B10`, `B11`, `B14`.
- Enforces optimistic locking (`version` check -> `ConflictError` / `409`), run-scoped `request_observations` (`(run_id, request_id)`), and `audit_sequence_state` single-row `FOR UPDATE` counter.

## Tasks
- [x] Configure `alembic.ini` and `migrations/versions/0001_initial_schema.py` creating all P0 + P1 tables, indexes, and composite FKs from `docs/DB_SCHEMA.md`.
- [x] Implement `app/adapters/storage/postgres.py` (connection pool, `ping()` for `/health/ready`, transaction helper).
- [x] Implement `app/adapters/storage/audit_store.py` (`append_event` with `audit_sequence_state` lock, `get_history(entity_id)`, `get_events_after(seq)`).
- [x] Implement `app/adapters/storage/repositories.py` with optimistic locking (`version`), `slo_config_history`, `incidents.source_incident_id`, `actions.idempotency_key` + `args_digest`, and `operator_corrections`.
- [x] Implement `app/adapters/storage/outbox.py` with `lease_token` fencing (`UPDATE ... WHERE id=$1 AND lease_token=$2`) and dead-letter/retry handling.
- [x] Implement `app/adapters/storage/crypto.py` (AES-256-GCM authenticated encryption/decryption for `restricted_payloads`) and `app/adapters/storage/seed.py` (idempotent CLI/startup seeder).
- [x] Write `tests/integration/test_postgres_audit_outbox.py` testing migrations, gap-free `audit_seq`, optimistic lock conflict, idempotent action replay, outbox lease fencing, and AES-256-GCM round-trip.

## Done when
- `uv run pytest tests/architecture tests/integration/test_postgres_audit_outbox.py` passes `100%`
- `uv run mypy app extensions` and `uv run ruff check app extensions tests` exit `0`
- `alembic upgrade head` and `python -m app.adapters.storage.seed` succeed idempotently against Postgres

## Tests
- Concurrent `append_event` calls produce strictly monotonic, gap-free `audit_seq`.
- Stale `lease_token` update on `outbox_jobs` is rejected cleanly.
- Updating an incident with stale `version` raises `ConflictError`.
- `restricted_payloads` ciphertext cannot be decrypted with wrong AAD/key.

## Handled elsewhere
- FastAPI HTTP routes & RBAC: `B06`
- Durable worker process loop: `B10`
- P1 blockchain `AuditAnchor` / `ApprovalReceipt` / `ModelRegistry` adapters: `B17`

# ADR-002: PostgreSQL Append-Only Audit Ordering & Transactional Outbox

- **Status:** Accepted
- **Date:** 2026-12-04
- **Context:** Two FastAPI replicas (`api-1`, `api-2`) and a standalone worker share PostgreSQL 16+ (`REQ-012`, `REQ-025`, `docs/DB_SCHEMA.md` Rev 2). Event cursor polling (`GET /events?after=seq`) requires gap-free committed ordering, and action dispatch must survive worker crashes without duplicate external side effects.
- **Decision:**
  - `audit_sequence_state` (singleton row `1`) is locked with `SELECT ... FOR UPDATE` inside the same short transaction as `domain_events` inserts, guaranteeing strictly monotonic, gap-free `audit_seq` even when concurrent transactions roll back.
  - `outbox_jobs` uses `SELECT ... FOR UPDATE SKIP LOCKED` with `lease_token` fencing (`WHERE id = :id AND lease_owner = :worker_id AND lease_token = :lease_token AND lease_expires_at > :now`).
  - `remediation_actions.idempotency_key` + `args_digest` are checked before state preconditions so replays after `VERIFYING`/`RESOLVED` return HTTP `200` with `original_outcome`.
- **Consequences:** Zero lost events in cursor polling, zero duplicate action executions across crashed workers, and 409 `ConflictError` on stale optimistic `version` updates.

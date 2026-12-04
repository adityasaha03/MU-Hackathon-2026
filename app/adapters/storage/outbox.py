"""Durable transactional outbox_jobs repository with lease_token fencing."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection, Row

from app.adapters.storage.postgres import PostgresDatabase


@dataclass(frozen=True, slots=True)
class OutboxJob:
    """Persisted outbox job with lease fencing metadata."""

    id: str
    dispatch_key: str
    job_type: str
    event_id: str
    payload: dict[str, Any]
    state: str
    lease_owner: str | None
    lease_expires_at: datetime | None
    lease_token: int
    last_error: str | None
    completed_at: datetime | None
    attempts: int
    available_at: datetime


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _row_to_job(row: Row[Any]) -> OutboxJob:
    m = row._mapping
    return OutboxJob(
        id=str(m["id"]),
        dispatch_key=str(m["dispatch_key"]),
        job_type=str(m["job_type"]),
        event_id=str(m["event_id"]),
        payload=dict(m["payload"]),
        state=str(m["state"]),
        lease_owner=str(m["lease_owner"]) if m["lease_owner"] is not None else None,
        lease_expires_at=_ensure_utc(m["lease_expires_at"]),
        lease_token=int(m["lease_token"]),
        last_error=str(m["last_error"]) if m["last_error"] is not None else None,
        completed_at=_ensure_utc(m["completed_at"]),
        attempts=int(m["attempts"]),
        available_at=_ensure_utc(m["available_at"]) or datetime.now(UTC),
    )


class OutboxRepository:
    """FOR UPDATE SKIP LOCKED outbox store with lease_token fencing."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def enqueue_in_tx(
        self,
        conn: Connection,
        *,
        job_id: str,
        dispatch_key: str,
        job_type: str,
        event_id: str,
        payload: dict[str, Any],
        available_at: datetime | None = None,
    ) -> OutboxJob:
        """Insert a PENDING outbox job idempotently by dispatch_key inside caller tx."""
        avail = _ensure_utc(available_at) or datetime.now(UTC)
        row = conn.execute(
            text(
                """
                INSERT INTO outbox_jobs (
                    id, dispatch_key, job_type, event_id, payload, state, available_at
                )
                VALUES (
                    :id, :dispatch_key, :job_type, :event_id,
                    CAST(:payload AS jsonb), 'PENDING', :available_at
                )
                ON CONFLICT (dispatch_key) DO UPDATE
                    SET dispatch_key = outbox_jobs.dispatch_key
                RETURNING id, dispatch_key, job_type, event_id, payload, state,
                          lease_owner, lease_expires_at, lease_token, last_error,
                          completed_at, attempts, available_at
                """
            ),
            {
                "id": job_id,
                "dispatch_key": dispatch_key,
                "job_type": job_type,
                "event_id": event_id,
                "payload": json.dumps(payload),
                "available_at": avail,
            },
        ).one()
        return _row_to_job(row)

    def enqueue(
        self,
        *,
        job_id: str,
        dispatch_key: str,
        job_type: str,
        event_id: str,
        payload: dict[str, Any],
        available_at: datetime | None = None,
    ) -> OutboxJob:
        """Insert a PENDING outbox job idempotently."""
        with self._db.transaction() as conn:
            return self.enqueue_in_tx(
                conn,
                job_id=job_id,
                dispatch_key=dispatch_key,
                job_type=job_type,
                event_id=event_id,
                payload=payload,
                available_at=available_at,
            )

    def lease_next(
        self,
        *,
        worker_id: str,
        lease_seconds: int = 30,
        job_types: tuple[str, ...] | None = None,
        now: datetime | None = None,
    ) -> OutboxJob | None:
        """Atomically lease one eligible PENDING or expired LEASED job."""
        current = _ensure_utc(now) or datetime.now(UTC)
        expires = current + timedelta(seconds=lease_seconds)

        with self._db.transaction() as conn:
            if job_types:
                candidate = conn.execute(
                    text(
                        """
                        SELECT id
                        FROM outbox_jobs
                        WHERE job_type = ANY(:job_types)
                          AND (
                            (state = 'PENDING' AND available_at <= :now)
                            OR (state = 'LEASED' AND lease_expires_at <= :now)
                          )
                        ORDER BY available_at ASC, id ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT 1
                        """
                    ),
                    {"job_types": list(job_types), "now": current},
                ).first()
            else:
                candidate = conn.execute(
                    text(
                        """
                        SELECT id
                        FROM outbox_jobs
                        WHERE (state = 'PENDING' AND available_at <= :now)
                           OR (state = 'LEASED' AND lease_expires_at <= :now)
                        ORDER BY available_at ASC, id ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT 1
                        """
                    ),
                    {"now": current},
                ).first()

            if candidate is None:
                return None

            row = conn.execute(
                text(
                    """
                    UPDATE outbox_jobs
                    SET state = 'LEASED',
                        lease_owner = :worker_id,
                        lease_expires_at = :expires,
                        lease_token = lease_token + 1,
                        attempts = attempts + 1
                    WHERE id = :id
                    RETURNING id, dispatch_key, job_type, event_id, payload, state,
                              lease_owner, lease_expires_at, lease_token, last_error,
                              completed_at, attempts, available_at
                    """
                ),
                {"id": str(candidate[0]), "worker_id": worker_id, "expires": expires},
            ).one()
            return _row_to_job(row)

    def heartbeat(
        self,
        *,
        job_id: str,
        worker_id: str,
        lease_token: int,
        extend_seconds: int = 30,
        now: datetime | None = None,
    ) -> bool:
        """Renew lease only if owner, lease_token, and active expiry still match."""
        current = _ensure_utc(now) or datetime.now(UTC)
        new_expiry = current + timedelta(seconds=extend_seconds)
        with self._db.transaction() as conn:
            result = conn.execute(
                text(
                    """
                    UPDATE outbox_jobs
                    SET lease_expires_at = :new_expiry
                    WHERE id = :id
                      AND state = 'LEASED'
                      AND lease_owner = :worker_id
                      AND lease_token = :lease_token
                      AND lease_expires_at > :now
                    """
                ),
                {
                    "id": job_id,
                    "worker_id": worker_id,
                    "lease_token": lease_token,
                    "new_expiry": new_expiry,
                    "now": current,
                },
            )
            return int(result.rowcount or 0) == 1

    def complete(
        self,
        *,
        job_id: str,
        worker_id: str,
        lease_token: int,
        now: datetime | None = None,
    ) -> bool:
        """Mark job DONE and clear lease fields iff fenced owner/token/lease still hold."""
        current = _ensure_utc(now) or datetime.now(UTC)
        with self._db.transaction() as conn:
            result = conn.execute(
                text(
                    """
                    UPDATE outbox_jobs
                    SET state = 'DONE',
                        lease_owner = NULL,
                        lease_expires_at = NULL,
                        completed_at = :completed_at,
                        last_error = NULL
                    WHERE id = :id
                      AND state = 'LEASED'
                      AND lease_owner = :worker_id
                      AND lease_token = :lease_token
                      AND lease_expires_at > :now
                    """
                ),
                {
                    "id": job_id,
                    "worker_id": worker_id,
                    "lease_token": lease_token,
                    "completed_at": current,
                    "now": current,
                },
            )
            return int(result.rowcount or 0) == 1

    def fail(
        self,
        *,
        job_id: str,
        worker_id: str,
        lease_token: int,
        error_detail: str,
        max_attempts: int = 5,
        retry_delay_seconds: int = 10,
        now: datetime | None = None,
    ) -> str | None:
        """Fail fenced job: schedule PENDING retry with backoff or move to terminal FAILED.

        Returns resulting state ('PENDING' or 'FAILED'), or None if lease fencing failed.
        """
        current = _ensure_utc(now) or datetime.now(UTC)
        sanitized_err = error_detail[:500]
        with self._db.transaction() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT attempts
                    FROM outbox_jobs
                    WHERE id = :id
                      AND state = 'LEASED'
                      AND lease_owner = :worker_id
                      AND lease_token = :lease_token
                    FOR UPDATE
                    """
                ),
                {
                    "id": job_id,
                    "worker_id": worker_id,
                    "lease_token": lease_token,
                },
            ).first()
            if row is None:
                return None

            attempts = int(row[0])
            if attempts >= max_attempts:
                next_state = "FAILED"
                next_available = current
            else:
                next_state = "PENDING"
                backoff = retry_delay_seconds * (2 ** max(attempts - 1, 0))
                next_available = current + timedelta(seconds=backoff)

            conn.execute(
                text(
                    """
                    UPDATE outbox_jobs
                    SET state = :next_state,
                        lease_owner = NULL,
                        lease_expires_at = NULL,
                        last_error = :last_error,
                        available_at = :available_at
                    WHERE id = :id
                      AND lease_token = :lease_token
                    """
                ),
                {
                    "id": job_id,
                    "lease_token": lease_token,
                    "next_state": next_state,
                    "last_error": sanitized_err,
                    "available_at": next_available,
                },
            )
            return next_state

    def get(self, job_id: str) -> OutboxJob | None:
        """Fetch a job by ID."""
        with self._db.connection() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT id, dispatch_key, job_type, event_id, payload, state,
                           lease_owner, lease_expires_at, lease_token, last_error,
                           completed_at, attempts, available_at
                    FROM outbox_jobs
                    WHERE id = :id
                    """
                ),
                {"id": job_id},
            ).first()
        return _row_to_job(row) if row is not None else None

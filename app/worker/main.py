"""Standalone durable Worker process leasing outbox_jobs with lease_token fencing (B10)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from app.adapters.remediation.git_saga import GitSagaRemediationAdapter, LocalGitSandbox
from app.adapters.storage.audit_store import PostgresAuditStore
from app.adapters.storage.outbox import OutboxJob, OutboxRepository
from app.adapters.storage.postgres import PostgresDatabase
from app.core.domain.enums import (
    HistoryEventType,
    IdempotencyClass,
    LadderLevel,
    Reversibility,
    Role,
)
from app.core.domain.incident_models import RemediationAction
from app.core.events.types import DomainEvent
from app.core.ports.remediation import RemediationOutcome, RemediationPort


class SimulatedClusterRemediationPort:
    """Fallback RemediationPort for simulated cluster actions & Git Saga routing."""

    def __init__(self, git_saga: GitSagaRemediationAdapter | None = None) -> None:
        self._git_saga = git_saga
        self._executed: dict[str, RemediationOutcome] = {}

    async def dry_run(self, action: RemediationAction) -> RemediationOutcome:
        if action.action in {"open_revert_pr", "open_compensating_pr"} and self._git_saga:
            return await self._git_saga.dry_run(action)
        return RemediationOutcome(
            action_id=action.action_id,
            idempotency_key=action.idempotency_key or action.action_id,
            succeeded=True,
            status="DRY_RUN_OK",
            detail=f"Dry-run ok for {action.action} on {action.target}",
        )

    async def execute(self, action: RemediationAction) -> RemediationOutcome:
        idem = action.idempotency_key or action.action_id
        if idem in self._executed:
            return self._executed[idem]
        if action.action in {"open_revert_pr", "open_compensating_pr"} and self._git_saga:
            outcome = await self._git_saga.execute(action)
            self._executed[idem] = outcome
            return outcome
        outcome = RemediationOutcome(
            action_id=action.action_id,
            idempotency_key=idem,
            succeeded=True,
            status="EXECUTED",
            detail=f"Applied {action.action} on {action.target}",
            external_ref=f"sim-{action.action_id}",
            output={
                "action": action.action,
                "target": action.target,
                "args": action.args,
                "status": "executed",
            },
        )
        self._executed[idem] = outcome
        return outcome

    async def reconcile(self, idempotency_key: str) -> RemediationOutcome:
        if idempotency_key in self._executed:
            return self._executed[idempotency_key]
        if self._git_saga is not None:
            git_rec = await self._git_saga.reconcile(idempotency_key)
            if git_rec.status != "UNKNOWN":
                return git_rec
        return RemediationOutcome(
            action_id=idempotency_key,
            idempotency_key=idempotency_key,
            succeeded=False,
            status="UNKNOWN",
            detail="No prior external op recorded.",
        )

    async def undo(self, action: RemediationAction) -> RemediationOutcome:
        if action.action in {"open_revert_pr", "open_compensating_pr"} and self._git_saga:
            return await self._git_saga.undo(action)
        return RemediationOutcome(
            action_id=action.action_id,
            idempotency_key=action.idempotency_key or action.action_id,
            succeeded=True,
            status="COMPENSATED",
            detail=f"Compensated {action.action} on {action.target}",
        )


class DurableWorker:
    """Independent worker process polling outbox_jobs with lease_token fencing."""

    def __init__(
        self,
        db: PostgresDatabase,
        *,
        worker_id: str | None = None,
        remediation: RemediationPort | None = None,
        lease_seconds: int = 30,
        poll_interval_seconds: float = 0.5,
    ) -> None:
        self._db = db
        self.worker_id = worker_id or f"worker-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self._outbox = OutboxRepository(db)
        self._audit_store = PostgresAuditStore(db)
        self._lease_seconds = lease_seconds
        self._poll_interval = poll_interval_seconds
        if remediation is not None:
            self._remediation: RemediationPort = remediation
        else:
            sandbox = LocalGitSandbox()
            self._remediation = SimulatedClusterRemediationPort(
                GitSagaRemediationAdapter(sandbox, audit_store=self._audit_store)
            )

    def record_heartbeat(self, now: datetime | None = None) -> None:
        """Upsert worker_heartbeats row for /health/ready and R13 monitoring."""
        ts = now or datetime.now(UTC)
        with self._db.transaction() as conn:
            metrics_row = conn.execute(
                text(
                    """
                    SELECT COUNT(*) AS depth,
                           COALESCE(
                               EXTRACT(EPOCH FROM (:now - MIN(available_at)))::INTEGER,
                               0
                           ) AS oldest_age
                    FROM outbox_jobs
                    WHERE state IN ('PENDING', 'LEASED')
                    """
                ),
                {"now": ts},
            ).one()
            depth = int(metrics_row._mapping["depth"])
            oldest = max(0, int(metrics_row._mapping["oldest_age"]))
            conn.execute(
                text(
                    """
                    INSERT INTO worker_heartbeats (
                        worker_id, last_seen_at, queue_depth, oldest_job_age_sec
                    )
                    VALUES (:wid, :ts, :depth, :oldest)
                    ON CONFLICT (worker_id) DO UPDATE
                        SET last_seen_at = EXCLUDED.last_seen_at,
                            queue_depth = EXCLUDED.queue_depth,
                            oldest_job_age_sec = EXCLUDED.oldest_job_age_sec
                    """
                ),
                {"wid": self.worker_id, "ts": ts, "depth": depth, "oldest": oldest},
            )

    def _build_domain_action(self, job: OutboxJob) -> RemediationAction:
        p = job.payload
        action_id = str(p["action_id"])
        with self._db.connection() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT ladder_level, action, target, args, idempotency_class,
                           reversibility, blast_radius, precondition_version, idempotency_key
                    FROM remediation_actions
                    WHERE id = :action_id
                    """
                ),
                {"action_id": action_id},
            ).first()
        if row is None:
            raise RuntimeError(f"Action '{action_id}' missing from remediation_actions.")
        m = row._mapping
        precond = m["precondition_version"]
        return RemediationAction(
            action_id=action_id,
            ladder_level=LadderLevel(str(m["ladder_level"])),
            action=str(m["action"]),
            target=str(m["target"]),
            args=dict(m["args"]),
            idempotency_class=IdempotencyClass(str(m["idempotency_class"])),
            reversibility=Reversibility(str(m["reversibility"])),
            blast_radius_services=tuple(str(s) for s in (m["blast_radius"] or ())),
            precondition_version=int(precond) if precond is not None else None,
            idempotency_key=str(m["idempotency_key"]),
        )

    async def _process_job(self, job: OutboxJob) -> None:
        try:
            if job.job_type != "execute_action":
                self._outbox.complete(
                    job_id=job.id,
                    worker_id=self.worker_id,
                    lease_token=job.lease_token,
                )
                return

            action = self._build_domain_action(job)
            idem_key = action.idempotency_key or action.action_id
            incident_id = str(job.payload.get("incident_id", action.action_id))
            actor = str(job.payload.get("actor", self.worker_id))

            outcome: RemediationOutcome | None = None
            if job.attempts > 1:
                reconciled = await self._remediation.reconcile(idem_key)
                if reconciled.status != "UNKNOWN":
                    outcome = reconciled

            if outcome is None:
                outcome = await self._remediation.execute(action)

            completed = self._outbox.complete(
                job_id=job.id,
                worker_id=self.worker_id,
                lease_token=job.lease_token,
            )
            if not completed:
                # Fenced out by newer worker lease_token; do not write stale result
                return

            exec_state = "EXECUTED" if outcome.succeeded else outcome.status
            if exec_state not in {"EXECUTED", "REFUSED", "FAILED", "COMPENSATED"}:
                exec_state = "EXECUTED" if outcome.succeeded else "FAILED"

            outcome_payload: dict[str, Any] = dict(
                outcome.output
                or {
                    "action_id": action.action_id,
                    "status": exec_state,
                    "detail": outcome.detail,
                }
            )
            existing_stream = self._audit_store.read_stream_sync(incident_id)
            next_seq = (existing_stream[-1].sequence + 1) if existing_stream else 1
            ev_type = (
                HistoryEventType.ACTION_EXECUTED
                if outcome.succeeded
                else HistoryEventType.ACTION_COMPENSATED
            )
            ev = DomainEvent(
                event_id=f"EVT-{uuid.uuid4().hex[:12].upper()}",
                stream_id=incident_id,
                sequence=next_seq,
                entity_id=incident_id,
                event_type=ev_type,
                stage="remediate",
                actor=actor,
                role=Role.PLATFORM_ENGINEER,
                timestamp=datetime.now(UTC),
                note=outcome.detail,
                after_value={
                    "action_id": action.action_id,
                    "execution_state": exec_state,
                    "external_ref": outcome.external_ref,
                },
            )
            with self._db.transaction() as conn:
                conn.execute(
                    text(
                        """
                        UPDATE remediation_actions
                        SET execution_state = :state,
                            outcome_payload = CAST(:payload AS jsonb),
                            external_op_ref = :ext_ref
                        WHERE id = :action_id
                        """
                    ),
                    {
                        "action_id": action.action_id,
                        "state": exec_state,
                        "payload": json.dumps(outcome_payload),
                        "ext_ref": outcome.external_ref,
                    },
                )
                self._audit_store.append_in_tx(conn, (ev,))
        except Exception as exc:
            next_state = self._outbox.fail(
                job_id=job.id,
                worker_id=self.worker_id,
                lease_token=job.lease_token,
                error_detail=f"{type(exc).__name__}: {exc}",
            )
            if next_state == "FAILED" and "action_id" in job.payload:
                with self._db.transaction() as conn:
                    conn.execute(
                        text(
                            "UPDATE remediation_actions SET execution_state = 'FAILED' "
                            "WHERE id = :action_id"
                        ),
                        {"action_id": str(job.payload["action_id"])},
                    )

    async def run_once(self) -> bool:
        """Record heartbeat and process at most one eligible outbox job."""
        self.record_heartbeat()
        job = self._outbox.lease_next(
            worker_id=self.worker_id,
            lease_seconds=self._lease_seconds,
        )
        if job is None:
            return False
        await self._process_job(job)
        self.record_heartbeat()
        return True

    async def run_forever(self, stop_event: asyncio.Event | None = None) -> None:
        """Continuously poll outbox_jobs until stop_event is set."""
        stopper = stop_event or asyncio.Event()
        while not stopper.is_set():
            processed = await self.run_once()
            if not processed:
                try:
                    await asyncio.wait_for(stopper.wait(), timeout=self._poll_interval)
                except TimeoutError:
                    continue


def main() -> None:
    """CLI entrypoint for `python -m app.worker` wired via composition root."""
    from app.bootstrap.container import build_container

    db = PostgresDatabase(prefer_pooled=False)
    container = build_container(db=db)
    worker = DurableWorker(db, remediation=container.remediation)
    stop_event = asyncio.Event()

    def _handle_signal(_sig: int, _frame: Any) -> None:
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(ValueError, OSError):
            signal.signal(sig, _handle_signal)

    try:
        asyncio.run(worker.run_forever(stop_event))
    finally:
        db.dispose()

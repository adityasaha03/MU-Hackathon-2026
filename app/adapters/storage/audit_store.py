"""PostgreSQL append-only AuditStore with transactional gap-free audit_seq ordering."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection, Row
from sqlalchemy.exc import IntegrityError

from app.adapters.storage.postgres import PostgresDatabase
from app.core.domain.enums import HistoryEventType, Role
from app.core.domain.errors import InvalidStateTransitionError
from app.core.events.types import DomainEvent


class ConflictError(InvalidStateTransitionError):
    """409 optimistic concurrency, stream sequence, or idempotency conflict."""


@dataclass(frozen=True, slots=True)
class PersistedDomainEvent:
    """Committed domain event paired with its gap-free global audit_seq."""

    audit_seq: int
    event: DomainEvent


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _row_to_persisted_event(row: Row[Any]) -> PersistedDomainEvent:
    mapping = row._mapping
    ts = mapping["timestamp"]
    if isinstance(ts, str):
        ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    event = DomainEvent(
        event_id=str(mapping["id"]),
        stream_id=str(mapping["stream_id"]),
        sequence=int(mapping["stream_seq"]),
        entity_id=str(mapping["entity_id"]),
        event_type=HistoryEventType(str(mapping["event_type"])),
        stage=str(mapping["stage"]),
        actor=str(mapping["actor"]),
        role=Role(str(mapping["role"])),
        timestamp=_ensure_utc(ts),
        note=str(mapping["note"]),
        before_value=dict(mapping["before_value"]) if mapping["before_value"] is not None else None,
        after_value=dict(mapping["after_value"]) if mapping["after_value"] is not None else None,
        evidence_ids=tuple(str(item) for item in (mapping["evidence_ids"] or ())),
    )
    return PersistedDomainEvent(audit_seq=int(mapping["audit_seq"]), event=event)


class PostgresAuditStore:
    """Append-only event store implementing app.core.ports.storage.AuditStore."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def append_in_tx(
        self,
        conn: Connection,
        events: Sequence[DomainEvent],
        expected_version: int | None = None,
    ) -> list[int]:
        """Append events inside an active transaction, returning allocated audit_seq values."""
        if not events:
            return []

        if expected_version is not None:
            streams = {ev.stream_id for ev in events}
            for stream_id in sorted(streams):
                current_seq_row = conn.execute(
                    text(
                        "SELECT COALESCE(MAX(stream_seq), 0) "
                        "FROM domain_events WHERE stream_id = :stream_id"
                    ),
                    {"stream_id": stream_id},
                ).first()
                current_seq = int(current_seq_row[0]) if current_seq_row is not None else 0
                if current_seq != expected_version:
                    raise ConflictError(
                        "Optimistic concurrency conflict on event stream.",
                        f"Stream '{stream_id}' expected version {expected_version}, "
                        f"found {current_seq}.",
                    )

        last_seq_row = conn.execute(
            text(
                "SELECT last_seq FROM audit_sequence_state "
                "WHERE singleton_id = 1 FOR UPDATE"
            )
        ).first()
        if last_seq_row is None:
            raise RuntimeError("audit_sequence_state singleton row (1) is missing.")

        current_audit_seq = int(last_seq_row[0])
        assigned_seqs = [current_audit_seq + idx + 1 for idx in range(len(events))]
        new_last_seq = assigned_seqs[-1]

        conn.execute(
            text(
                "UPDATE audit_sequence_state SET last_seq = :last_seq WHERE singleton_id = 1"
            ),
            {"last_seq": new_last_seq},
        )

        insert_stmt = text(
            """
            INSERT INTO domain_events (
                audit_seq,
                id,
                stream_id,
                stream_seq,
                entity_id,
                event_type,
                stage,
                actor,
                role,
                timestamp,
                note,
                before_value,
                after_value,
                evidence_ids
            )
            VALUES (
                :audit_seq,
                :id,
                :stream_id,
                :stream_seq,
                :entity_id,
                :event_type,
                :stage,
                :actor,
                :role,
                :timestamp,
                :note,
                CAST(:before_value AS jsonb),
                CAST(:after_value AS jsonb),
                CAST(:evidence_ids AS jsonb)
            )
            """
        )

        try:
            for audit_seq, ev in zip(assigned_seqs, events, strict=True):
                conn.execute(
                    insert_stmt,
                    {
                        "audit_seq": audit_seq,
                        "id": ev.event_id,
                        "stream_id": ev.stream_id,
                        "stream_seq": ev.sequence,
                        "entity_id": ev.entity_id,
                        "event_type": ev.event_type.value,
                        "stage": ev.stage,
                        "actor": ev.actor,
                        "role": ev.role.value,
                        "timestamp": _ensure_utc(ev.timestamp),
                        "note": ev.note,
                        "before_value": (
                            json.dumps(ev.before_value) if ev.before_value is not None else None
                        ),
                        "after_value": (
                            json.dumps(ev.after_value) if ev.after_value is not None else None
                        ),
                        "evidence_ids": json.dumps(list(ev.evidence_ids)),
                    },
                )
        except IntegrityError as exc:
            raise ConflictError(
                "Duplicate event ID or stream sequence conflict.",
                "domain_events rejected duplicate id or (stream_id, stream_seq).",
            ) from exc

        return assigned_seqs

    def append_events(
        self,
        events: Sequence[DomainEvent],
        expected_version: int | None = None,
    ) -> list[int]:
        """Atomically append one or more events in a single transaction."""
        with self._db.transaction() as conn:
            return self.append_in_tx(conn, events, expected_version=expected_version)

    def append_event(
        self,
        event: DomainEvent,
        expected_version: int | None = None,
    ) -> int:
        """Atomically append a single event and return its gap-free audit_seq."""
        seqs = self.append_events((event,), expected_version=expected_version)
        return seqs[0]

    def read_stream_sync(self, stream_id: str) -> tuple[DomainEvent, ...]:
        """Read all committed events for a stream ordered by stream_seq ASC."""
        with self._db.connection() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT audit_seq, id, stream_id, stream_seq, entity_id, event_type,
                           stage, actor, role, timestamp, note, before_value,
                           after_value, evidence_ids
                    FROM domain_events
                    WHERE stream_id = :stream_id
                    ORDER BY stream_seq ASC
                    """
                ),
                {"stream_id": stream_id},
            ).fetchall()
        return tuple(_row_to_persisted_event(row).event for row in rows)

    def get_history(self, entity_id: str) -> list[PersistedDomainEvent]:
        """Return committed audit history for an entity ordered by audit_seq ASC."""
        with self._db.connection() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT audit_seq, id, stream_id, stream_seq, entity_id, event_type,
                           stage, actor, role, timestamp, note, before_value,
                           after_value, evidence_ids
                    FROM domain_events
                    WHERE entity_id = :entity_id
                    ORDER BY audit_seq ASC
                    """
                ),
                {"entity_id": entity_id},
            ).fetchall()
        return [_row_to_persisted_event(row) for row in rows]

    def get_events_after(
        self,
        after_seq: int = 0,
        *,
        limit: int = 100,
    ) -> list[PersistedDomainEvent]:
        """Return committed events strictly after cursor `after_seq`, ordered by audit_seq ASC."""
        with self._db.connection() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT audit_seq, id, stream_id, stream_seq, entity_id, event_type,
                           stage, actor, role, timestamp, note, before_value,
                           after_value, evidence_ids
                    FROM domain_events
                    WHERE audit_seq > :after_seq
                    ORDER BY audit_seq ASC
                    LIMIT :limit
                    """
                ),
                {"after_seq": after_seq, "limit": limit},
            ).fetchall()
        return [_row_to_persisted_event(row) for row in rows]

    async def append(
        self,
        events: tuple[DomainEvent, ...],
        expected_version: int | None = None,
    ) -> None:
        """AuditStore port method: persist events transactionally."""
        await asyncio.to_thread(self.append_events, events, expected_version)

    async def read_stream(self, stream_id: str) -> tuple[DomainEvent, ...]:
        """AuditStore port method: read ordered events for a stream."""
        return await asyncio.to_thread(self.read_stream_sync, stream_id)

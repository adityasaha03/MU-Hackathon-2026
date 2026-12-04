"""Routes for GET /revisions and POST /incidents/{id}/attribution (B09, PS §§11-12)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.adapters.changes.multi_source import (
    ALL_CHANGE_SOURCES,
    MultiSourceChangeEventAdapter,
)
from app.adapters.storage.audit_store import PostgresAuditStore
from app.adapters.storage.postgres import PostgresDatabase
from app.api.auth import Principal, require_permission
from app.api.validation import parse_json_body
from app.core.domain.enums import (
    ChangeSource,
    DecisionState,
    HistoryEventType,
    IncidentStatus,
    Role,
)
from app.core.domain.errors import InvalidInputError, NotFoundError
from app.core.domain.state_machine import IncidentStateMachine, TransitionContext
from app.core.events.types import DomainEvent
from app.core.ports.changes import ChangeEventPort

router = APIRouter(tags=["changes-and-attribution"])


class AttributionRequestPayload(BaseModel):
    """PS §12 attribution confirm or decline body."""

    action: str | None = None
    object_kind: str | None = None
    object_name: str | None = None
    field: str | None = None
    previous_value: str | None = None
    current_value: str | None = None
    change_event: str | None = None
    actor: str = Field(min_length=1)
    ruled_out: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    question: str | None = None


def _get_db(request: Request) -> PostgresDatabase:
    db: PostgresDatabase | None = getattr(request.app.state, "db", None)
    if db is None:
        raise RuntimeError("Database connection pool is not attached to app.state.db.")
    return db


def _get_change_adapter(request: Request) -> ChangeEventPort:
    custom: ChangeEventPort | None = getattr(request.app.state, "change_adapter", None)
    if custom is not None:
        return custom
    return MultiSourceChangeEventAdapter(db=_get_db(request))


@router.get("/revisions")
async def list_revisions(
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
    repository: Annotated[str | None, Query()] = None,
    path: Annotated[str | None, Query()] = None,
    source: Annotated[ChangeSource | None, Query()] = None,
    window_start: Annotated[datetime | None, Query()] = None,
    window_end: Annotated[datetime | None, Query()] = None,
) -> dict[str, Any]:
    """Return normalized change revisions across all 4 sources (R10)."""
    adapter = _get_change_adapter(request)
    sources = (source,) if source is not None else None
    batch = await adapter.list_changes(
        repository=repository,
        path=path,
        sources=sources,
        window_start=window_start,
        window_end=window_end,
    )
    return {
        "revisions": [
            {
                "revision_id": r.revision_id,
                "source": r.source.value,
                "object_kind": r.object_kind,
                "object_name": r.object_name,
                "field_path": r.field_path,
                "previous_value": r.previous_value,
                "current_value": r.current_value,
                "author": r.author,
                "merger": r.merger,
                "service_account": r.service_account,
                "committed_at": r.committed_at.astimezone(UTC).isoformat(),
                "effective_sync_at": (
                    r.effective_sync_at.astimezone(UTC).isoformat()
                    if r.effective_sync_at is not None
                    else None
                ),
                "is_emergency": r.is_emergency,
                "emergency_id": r.emergency_id,
                "self_heal_managed": r.self_heal_managed,
            }
            for r in batch.revisions
        ],
        "sources_searched": [s.value for s in batch.sources_searched],
        "unavailable_sources": dict(batch.unavailable_sources),
    }


@router.post("/incidents/{incident_id}/attribution")
async def submit_attribution(
    incident_id: str,
    request: Request,
    principal: Annotated[
        Principal,
        Depends(
            require_permission(
                "incident:confirm_attribution",
                extra_roles=(Role.PLATFORM_ENGINEER,),
            )
        ),
    ],
) -> dict[str, Any]:
    """Confirm or decline incident root-cause attribution (PS §12)."""
    payload = await parse_json_body(request, AttributionRequestPayload)

    is_decline = payload.action == "decline"
    if not is_decline:
        missing = [
            name
            for name, val in (
                ("object_kind", payload.object_kind),
                ("object_name", payload.object_name),
                ("field", payload.field),
                ("current_value", payload.current_value),
                ("change_event", payload.change_event),
            )
            if not val
        ]
        if missing:
            raise InvalidInputError(
                f"Missing required attribution fields: {', '.join(missing)}.",
                f"Provide {', '.join(missing)} or set action='decline'.",
            )
        if not payload.ruled_out:
            raise InvalidInputError(
                "Missing 'ruled_out' alternatives.",
                "Attribution requires >=1 ruled-out alternative explanation.",
            )

    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    from app.adapters.storage.repositories import IncidentRepository

    repo = IncidentRepository(db, audit_store=audit_store)
    current = repo.get_incident(incident_id)
    if current is None:
        raise NotFoundError(
            "Incident not found.",
            f"Unknown incident '{incident_id}'; never substituting another ID.",
        )

    target_status = (
        IncidentStatus.NEEDS_REVIEW if is_decline else IncidentStatus.ATTRIBUTED
    )
    target_decision = (
        DecisionState.DECLINED if is_decline else DecisionState.CONFIRMED
    )
    IncidentStateMachine.transition(
        current,
        target_status,
        TransitionContext(
            actor=payload.actor,
            reason=payload.question or "Operator attribution decision",
        ),
    )

    attr_id = f"ATTR-{uuid.uuid4().hex[:10].upper()}"
    event_id = f"EVT-{uuid.uuid4().hex[:12].upper()}"
    now = datetime.now(UTC)
    existing_stream = audit_store.read_stream_sync(incident_id)
    next_seq = (existing_stream[-1].sequence + 1) if existing_stream else 1

    cause_snapshot: dict[str, Any] | None = None
    if not is_decline:
        cause_snapshot = {
            "object_kind": payload.object_kind,
            "object_name": payload.object_name,
            "field": payload.field,
            "previous_value": payload.previous_value or "",
            "current_value": payload.current_value,
            "change_event": payload.change_event,
            "actor": payload.actor,
            "ruled_out": list(payload.ruled_out),
            "evidence_ids": list(payload.evidence_ids),
        }

    event_type = (
        HistoryEventType.CAUSE_DECLINED
        if is_decline
        else HistoryEventType.CAUSE_ATTRIBUTED
    )
    event = DomainEvent(
        event_id=event_id,
        stream_id=incident_id,
        sequence=next_seq,
        entity_id=incident_id,
        event_type=event_type,
        stage="attribute",
        actor=payload.actor,
        role=principal.role,
        timestamp=now,
        note=(
            f"Attribution declined -> NEEDS_REVIEW: {payload.question or 'missing evidence'}"
            if is_decline
            else (
                f"Attributed {payload.object_kind}/{payload.object_name}.{payload.field} "
                f"({payload.change_event})"
            )
        ),
        before_value={
            "status": current.status.value,
            "decision_state": current.decision_state.value,
        },
        after_value={
            "status": target_status.value,
            "decision_state": target_decision.value,
            "attributed_cause": cause_snapshot,
        },
        evidence_ids=tuple(payload.evidence_ids),
    )

    sources_list = [s.value for s in ALL_CHANGE_SOURCES]
    with db.transaction() as conn:
        res = conn.execute(
            text(
                """
                UPDATE incidents
                SET status = :status,
                    decision_state = :decision_state,
                    attributed_cause = COALESCE(
                        CAST(:attributed_cause AS jsonb),
                        attributed_cause
                    ),
                    version = version + 1,
                    updated_at = now()
                WHERE id = :id AND version = :expected_version
                """
            ),
            {
                "id": incident_id,
                "expected_version": current.version,
                "status": target_status.value,
                "decision_state": target_decision.value,
                "attributed_cause": (
                    json.dumps(cause_snapshot) if cause_snapshot is not None else None
                ),
            },
        )
        if int(res.rowcount or 0) == 0:
            from app.adapters.storage.audit_store import ConflictError

            raise ConflictError(
                "Optimistic concurrency conflict on incident.",
                f"Incident '{incident_id}' was modified concurrently.",
            )

        conn.execute(
            text(
                """
                INSERT INTO attributions (
                    id, incident_id, object_kind, object_name, field,
                    previous_value, current_value, change_event,
                    evidence_ids, ruled_out, candidates, sources_searched,
                    missing_evidence, operator_question, actor, is_confirmed
                )
                VALUES (
                    :id, :incident_id, :object_kind, :object_name, :field,
                    :previous_value, :current_value, :change_event,
                    CAST(:evidence_ids AS jsonb), CAST(:ruled_out AS jsonb),
                    '[]'::jsonb, CAST(:sources_searched AS jsonb),
                    CAST(:missing_evidence AS jsonb), :operator_question,
                    :actor, :is_confirmed
                )
                """
            ),
            {
                "id": attr_id,
                "incident_id": incident_id,
                "object_kind": None if is_decline else payload.object_kind,
                "object_name": None if is_decline else payload.object_name,
                "field": None if is_decline else payload.field,
                "previous_value": None if is_decline else payload.previous_value,
                "current_value": None if is_decline else payload.current_value,
                "change_event": None if is_decline else payload.change_event,
                "evidence_ids": json.dumps(payload.evidence_ids),
                "ruled_out": json.dumps(payload.ruled_out),
                "sources_searched": json.dumps(sources_list),
                "missing_evidence": json.dumps(payload.missing_evidence),
                "operator_question": payload.question,
                "actor": payload.actor,
                "is_confirmed": not is_decline,
            },
        )
        audit_store.append_in_tx(conn, (event,))

    return {
        "incident_id": incident_id,
        "status": target_status.value,
        "decision_state": target_decision.value,
        "attribution": (
            {
                "id": attr_id,
                "object_kind": payload.object_kind or "",
                "object_name": payload.object_name or "",
                "field": payload.field or "",
                "previous_value": payload.previous_value or "",
                "current_value": payload.current_value or "",
                "change_event": payload.change_event or "",
                "actor": payload.actor,
                "ruled_out": payload.ruled_out,
                "evidence_ids": payload.evidence_ids,
                "missing_evidence": payload.missing_evidence,
                "needs_review": is_decline,
                "operator_question": payload.question,
            }
        ),
        "event_id": event_id,
    }

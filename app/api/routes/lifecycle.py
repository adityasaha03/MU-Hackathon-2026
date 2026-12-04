"""Lifecycle write routes: plans, approvals, actions, verification, and closure (B10, §11-§12)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.adapters.storage.audit_store import ConflictError, PostgresAuditStore
from app.adapters.storage.outbox import OutboxRepository
from app.adapters.storage.postgres import PostgresDatabase
from app.adapters.storage.repositories import IncidentRepository
from app.adapters.storage.repositories import compute_args_digest as repo_args_digest
from app.api.auth import Principal, require_permission
from app.api.validation import parse_json_body
from app.core.domain.enums import (
    ApprovalDecision,
    ChangeSource,
    ErrorCode,
    HistoryEventType,
    IdempotencyClass,
    IncidentStatus,
    LadderLevel,
    Reversibility,
    Role,
)
from app.core.domain.errors import (
    ApprovalRequiredError,
    InvalidStateTransitionError,
    NotFoundError,
    RecentHumanChangeError,
    SelfHealConflictError,
    VerificationRequiredError,
)
from app.core.domain.incident_models import (
    ApprovalRecord,
    RemediationAction,
    RemediationPlan,
    VerificationRecord,
)
from app.core.domain.models import ConfigRevision
from app.core.domain.state_machine import IncidentStateMachine, TransitionContext
from app.core.events.types import DomainEvent
from app.core.policies.safety_chain import ControllerState, SafetyChain, SafetyContext
from app.core.stages.verify import verify_recovery

router = APIRouter(prefix="/incidents/{incident_id}", tags=["lifecycle"])


class PlanActionInput(BaseModel):
    """Single action item inside POST /incidents/{id}/plans."""

    ladder_level: LadderLevel
    action: str = Field(min_length=1)
    target: str = Field(min_length=1)
    args: dict[str, Any] = Field(default_factory=dict)
    idempotency_class: IdempotencyClass
    reversibility: Reversibility
    blast_radius: list[str] | str = Field(default_factory=list)
    precondition_version: str | int | None = None
    idempotency_key: str | None = None


class CreatePlanPayload(BaseModel):
    """Body for POST /incidents/{id}/plans."""

    actions: list[PlanActionInput] = Field(min_length=1)
    actor: str = Field(min_length=1)


class SubmitApprovalPayload(BaseModel):
    """Body for POST /incidents/{id}/approvals."""

    plan_id: str = Field(min_length=1)
    action_id: str | None = None
    decision: ApprovalDecision
    args_digest: str = Field(min_length=1)
    edited_actions: list[PlanActionInput] | None = None
    rationale: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    expires_in_minutes: int = Field(default=60, ge=1, le=1440)


class ExecuteActionPayload(BaseModel):
    """Body for POST /incidents/{id}/actions (PS §12 worked shape)."""

    plan_id: str = Field(min_length=1)
    action_id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    target: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    args: dict[str, Any] | None = None


class SubmitVerificationPayload(BaseModel):
    """Body for POST /incidents/{id}/verification."""

    cause_removed: bool
    symptom_resolved: bool
    hold_seconds: int = Field(ge=0)
    coverage_pct: Decimal = Field(ge=0)
    before_sli: Decimal
    after_sli: Decimal
    actor: str = Field(min_length=1)
    note: str | None = None
    retry_amplification: Decimal = Field(default=Decimal("1.0"))
    target_sli: Decimal = Field(default=Decimal("0.999"))
    min_hold_seconds: int = Field(default=120, ge=0)
    min_coverage_pct: Decimal = Field(default=Decimal("0.95"))


class CloseIncidentPayload(BaseModel):
    """Body for POST /incidents/{id}/closure."""

    actor: str = Field(min_length=1)
    note: str = Field(min_length=1)
    recovery_summary: str | None = None
    error_budget_consumed: Decimal | None = None


def _get_db(request: Request) -> PostgresDatabase:
    db: PostgresDatabase | None = getattr(request.app.state, "db", None)
    if db is None:
        raise RuntimeError("Database connection pool is not attached to app.state.db.")
    return db


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _normalize_blast_radius(raw: list[str] | str) -> tuple[str, ...]:
    if isinstance(raw, str):
        return tuple(s.strip() for s in raw.split(",") if s.strip())
    return tuple(str(s).strip() for s in raw if str(s).strip())


def _parse_int_or_none(val: Any) -> int | None:
    if val is None:
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _next_stream_seq(audit_store: PostgresAuditStore, stream_id: str) -> int:
    existing = audit_store.read_stream_sync(stream_id)
    return (existing[-1].sequence + 1) if existing else 1


def _load_target_revision(
    db: PostgresDatabase,
    target: str,
) -> tuple[ConfigRevision | None, ControllerState]:
    if "/" in target:
        obj_kind, obj_name = target.split("/", 1)
    else:
        obj_kind, obj_name = "", target

    with db.connection() as conn:
        row = conn.execute(
            text(
                """
                SELECT external_id, source_type, object_kind, object_name, field,
                       previous_value, current_value, author, merger, service_account,
                       committed_at, synced_at, is_emergency, emergency_change_id,
                       self_heal_enabled, controller_type
                FROM config_revisions
                WHERE (:kind = '' OR object_kind = :kind)
                  AND object_name = :name
                ORDER BY committed_at DESC
                LIMIT 1
                """
            ),
            {"kind": obj_kind, "name": obj_name},
        ).first()

    if row is None:
        return None, ControllerState()

    m = row._mapping
    committed = _ensure_utc(m["committed_at"])
    synced = _ensure_utc(m["synced_at"]) if m["synced_at"] is not None else None
    rev = ConfigRevision(
        revision_id=str(m["external_id"]),
        source=ChangeSource(str(m["source_type"])),
        object_kind=str(m["object_kind"]),
        object_name=str(m["object_name"]),
        field_path=str(m["field"]),
        previous_value=str(m["previous_value"] or ""),
        current_value=str(m["current_value"]),
        author=str(m["author"]),
        merger=str(m["merger"]) if m["merger"] is not None else None,
        service_account=str(m["service_account"]) if m["service_account"] is not None else None,
        committed_at=committed,
        effective_sync_at=synced,
        is_emergency=bool(m["is_emergency"]),
        emergency_id=(
            str(m["emergency_change_id"]) if m["emergency_change_id"] is not None else None
        ),
        self_heal_managed=bool(m["self_heal_enabled"]),
    )
    ctrl_state = ControllerState(
        self_heal_enabled=bool(m["self_heal_enabled"]),
        controller_name=str(m["controller_type"] or "argocd"),
    )
    return rev, ctrl_state


def _raise_safety_error(code: ErrorCode | None, message: str, detail: str) -> None:
    if code == ErrorCode.RECENT_HUMAN_CHANGE:
        raise RecentHumanChangeError(message, detail)
    if code == ErrorCode.SELF_HEAL_CONFLICT:
        raise SelfHealConflictError(message, detail)
    if code == ErrorCode.APPROVAL_REQUIRED:
        raise ApprovalRequiredError(message, detail)
    raise InvalidStateTransitionError(message, detail)


def _record_refusal_event(
    *,
    audit_store: PostgresAuditStore,
    incident_id: str,
    actor: str,
    role: Role,
    note: str,
    after_value: dict[str, Any],
) -> None:
    ev = DomainEvent(
        event_id=f"EVT-{uuid.uuid4().hex[:12].upper()}",
        stream_id=incident_id,
        sequence=_next_stream_seq(audit_store, incident_id),
        entity_id=incident_id,
        event_type=HistoryEventType.ACTION_REFUSED,
        stage="decide",
        actor=actor,
        role=role,
        timestamp=datetime.now(UTC),
        note=note,
        after_value=after_value,
    )
    audit_store.append_event(ev)


@router.post("/plans", status_code=status.HTTP_201_CREATED)
async def create_plan(
    incident_id: str,
    request: Request,
    principal: Annotated[
        Principal,
        Depends(
            require_permission(
                "incident:propose_plan",
                extra_roles=(Role.PLATFORM_ENGINEER,),
            )
        ),
    ],
) -> dict[str, Any]:
    """Propose an ordered remediation plan with SafetyChain preview (201)."""
    payload = await parse_json_body(request, CreatePlanPayload)
    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    repo = IncidentRepository(db, audit_store=audit_store)

    incident = repo.get_incident(incident_id)
    if incident is None:
        raise NotFoundError(
            "Incident not found.",
            f"Unknown incident '{incident_id}'; never substituting another ID.",
        )

    if incident.status == IncidentStatus.ATTRIBUTED:
        IncidentStateMachine.transition(
            incident,
            IncidentStatus.PLANNING,
            TransitionContext(actor=payload.actor, reason="Propose remediation plan"),
        )
    elif incident.status not in {IncidentStatus.PLANNING, IncidentStatus.AWAITING_APPROVAL}:
        raise InvalidStateTransitionError(
            f"Cannot propose plan while incident is {incident.status.value}.",
            f"Incident '{incident_id}' must be ATTRIBUTED or PLANNING before proposing plans.",
        )

    now = datetime.now(UTC)
    plan_id = f"PLAN-{uuid.uuid4().hex[:10].upper()}"
    safety_chain = SafetyChain()

    domain_actions: list[RemediationAction] = []
    gate_results: list[dict[str, Any]] = []
    requires_approval = False

    for idx, act_in in enumerate(payload.actions, start=1):
        act_id = f"ACT-{uuid.uuid4().hex[:8].upper()}-{idx}"
        blast = _normalize_blast_radius(act_in.blast_radius)
        domain_act = RemediationAction(
            action_id=act_id,
            ladder_level=act_in.ladder_level,
            action=act_in.action,
            target=act_in.target,
            args=dict(act_in.args),
            idempotency_class=act_in.idempotency_class,
            reversibility=act_in.reversibility,
            blast_radius_services=blast,
            precondition_version=_parse_int_or_none(act_in.precondition_version),
            idempotency_key=act_in.idempotency_key,
        )
        domain_actions.append(domain_act)

        rev, ctrl_state = _load_target_revision(db, act_in.target)
        via_saga = act_in.action in {"open_revert_pr", "open_compensating_pr"}
        verdict = safety_chain.evaluate(
            SafetyContext(
                action=domain_act,
                incident=incident,
                target_revision=rev,
                controller_state=ControllerState(
                    self_heal_enabled=ctrl_state.self_heal_enabled,
                    controller_name=ctrl_state.controller_name,
                    via_git_pr_saga=via_saga,
                ),
                autonomy_level=incident.autonomy_level,
                approval=None,
                clock_now=now,
            )
        )
        if not verdict.allowed:
            requires_approval = True
        gate_results.append(
            {
                "action_id": act_id,
                "allowed_autonomously": verdict.allowed,
                "route_to_git_saga": verdict.route_to_git_saga,
                "blocking_guard": (
                    verdict.blocking_guard.guard_name if verdict.blocking_guard else None
                ),
                "decisions": [
                    {
                        "guard": d.guard_name,
                        "passed": d.passed,
                        "code": d.code.value if d.code else None,
                        "message": d.message,
                    }
                    for d in verdict.decisions
                ],
            }
        )

    plan_status = "PENDING" if requires_approval else "NOT_REQUIRED"
    next_incident_status = (
        IncidentStatus.AWAITING_APPROVAL if requires_approval else IncidentStatus.PLANNING
    )

    plan = RemediationPlan(
        plan_id=plan_id,
        incident_id=incident_id,
        actions=tuple(domain_actions),
        requires_approval=requires_approval,
        status=plan_status,
        created_at=now,
    )
    repo.save_plan(plan, safety_verdict={"gate_results": gate_results})

    seq = _next_stream_seq(audit_store, incident_id)
    ev_type = (
        HistoryEventType.APPROVAL_REQUESTED
        if requires_approval
        else HistoryEventType.PLAN_PROPOSED
    )
    event = DomainEvent(
        event_id=f"EVT-{uuid.uuid4().hex[:12].upper()}",
        stream_id=incident_id,
        sequence=seq,
        entity_id=incident_id,
        event_type=ev_type,
        stage="decide",
        actor=payload.actor,
        role=principal.role,
        timestamp=now,
        note=f"Proposed plan {plan_id} ({len(domain_actions)} actions)",
        before_value={"status": incident.status.value},
        after_value={"status": next_incident_status.value, "plan_id": plan_id},
    )
    repo.update_incident_cas(
        incident_id=incident_id,
        expected_version=incident.version,
        status=next_incident_status,
        audit_event=event,
    )

    return {
        "plan_id": plan_id,
        "incident_id": incident_id,
        "status": next_incident_status.value,
        "approval_state": plan_status,
        "actions": [
            {
                "action_id": a.action_id,
                "ladder_level": a.ladder_level.value,
                "action": a.action,
                "target": a.target,
                "args": a.args,
                "args_digest": repo_args_digest(a.action, a.target, a.args),
                "idempotency_class": a.idempotency_class.value,
                "reversibility": a.reversibility.value,
                "blast_radius": list(a.blast_radius_services),
            }
            for a in domain_actions
        ],
        "safety_gate_results": gate_results,
        "requires_approval": requires_approval,
    }


@router.post("/approvals")
async def submit_approval(
    incident_id: str,
    request: Request,
    principal: Annotated[
        Principal,
        Depends(
            require_permission(
                "plan:approve",
                extra_roles=(Role.SERVICE_OWNER, Role.ENGINEERING_MANAGER),
            )
        ),
    ],
) -> dict[str, Any]:
    """Record human approval, edit, rejection, or escalation bound to exact args_digest."""
    payload = await parse_json_body(request, SubmitApprovalPayload)
    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    repo = IncidentRepository(db, audit_store=audit_store)

    incident = repo.get_incident(incident_id)
    if incident is None:
        raise NotFoundError(
            "Incident not found.",
            f"Unknown incident '{incident_id}'; never substituting another ID.",
        )

    with db.connection() as conn:
        plan_row = conn.execute(
            text(
                "SELECT id, approval_state FROM remediation_plans "
                "WHERE id = :plan_id AND incident_id = :incident_id"
            ),
            {"plan_id": payload.plan_id, "incident_id": incident_id},
        ).first()
        if plan_row is None:
            raise NotFoundError(
                "Remediation plan not found.",
                f"Unknown plan '{payload.plan_id}' for incident '{incident_id}'.",
            )

        action_rows = conn.execute(
            text(
                "SELECT id, args_digest FROM remediation_actions "
                "WHERE plan_id = :plan_id AND incident_id = :incident_id"
            ),
            {"plan_id": payload.plan_id, "incident_id": incident_id},
        ).fetchall()

    if payload.action_id is not None:
        matched = [r for r in action_rows if str(r._mapping["id"]) == payload.action_id]
        if not matched:
            raise NotFoundError(
                "Remediation action not found.",
                f"Action '{payload.action_id}' not found in plan '{payload.plan_id}'.",
            )
        current_digest = str(matched[0]._mapping["args_digest"])
        if payload.decision == ApprovalDecision.APPROVED and current_digest != payload.args_digest:
            raise ApprovalRequiredError(
                "Approved args_digest mismatch; reapproval required.",
                f"Expected digest {current_digest[:12]}, got {payload.args_digest[:12]}.",
            )

    now = datetime.now(UTC)
    approval_id = f"APR-{uuid.uuid4().hex[:10].upper()}"
    approval_state_map = {
        ApprovalDecision.APPROVED: "APPROVED",
        ApprovalDecision.EDITED: "EDITED",
        ApprovalDecision.REJECTED: "REJECTED",
        ApprovalDecision.ESCALATED: "ESCALATED",
    }
    new_approval_state = approval_state_map[payload.decision]

    new_inc_status = incident.status
    if payload.decision == ApprovalDecision.REJECTED:
        new_inc_status = IncidentStatus.NEEDS_REVIEW
    elif payload.decision == ApprovalDecision.ESCALATED:
        new_inc_status = IncidentStatus.ESCALATED

    if new_inc_status != incident.status:
        IncidentStateMachine.transition(
            incident,
            new_inc_status,
            TransitionContext(actor=payload.actor, reason=payload.rationale),
        )

    approval_record = ApprovalRecord(
        approval_id=approval_id,
        plan_id=payload.plan_id,
        action_id=payload.action_id,
        decision=payload.decision,
        args_digest=payload.args_digest,
        actor=payload.actor,
        role=principal.role,
        rationale=payload.rationale,
        decided_at=now,
    )
    repo.save_approval(
        approval_record,
        expires_at=now + timedelta(minutes=payload.expires_in_minutes),
    )

    event_id = f"EVT-{uuid.uuid4().hex[:12].upper()}"
    event = DomainEvent(
        event_id=event_id,
        stream_id=incident_id,
        sequence=_next_stream_seq(audit_store, incident_id),
        entity_id=incident_id,
        event_type=HistoryEventType.APPROVAL_DECIDED,
        stage="decide",
        actor=payload.actor,
        role=principal.role,
        timestamp=now,
        note=f"Plan {payload.plan_id} {payload.decision.value}: {payload.rationale}",
        after_value={
            "plan_id": payload.plan_id,
            "approval_state": new_approval_state,
            "args_digest": payload.args_digest,
        },
    )

    with db.transaction() as conn:
        conn.execute(
            text(
                "UPDATE remediation_plans SET approval_state = :state WHERE id = :plan_id"
            ),
            {"state": new_approval_state, "plan_id": payload.plan_id},
        )
        if payload.decision == ApprovalDecision.EDITED and payload.edited_actions:
            for idx, edited in enumerate(payload.edited_actions):
                if idx < len(action_rows):
                    aid = str(action_rows[idx]._mapping["id"])
                    new_digest = repo_args_digest(edited.action, edited.target, edited.args)
                    conn.execute(
                        text(
                            """
                            UPDATE remediation_actions
                            SET action = :action,
                                target = :target,
                                args = CAST(:args AS jsonb),
                                args_digest = :digest
                            WHERE id = :aid
                            """
                        ),
                        {
                            "aid": aid,
                            "action": edited.action,
                            "target": edited.target,
                            "args": json.dumps(edited.args),
                            "digest": new_digest,
                        },
                    )
        if new_inc_status != incident.status:
            res = conn.execute(
                text(
                    "UPDATE incidents SET status = :st, version = version + 1, updated_at = now() "
                    "WHERE id = :id AND version = :ver"
                ),
                {"st": new_inc_status.value, "id": incident_id, "ver": incident.version},
            )
            if int(res.rowcount or 0) == 0:
                raise ConflictError(
                    "Optimistic concurrency conflict on incident.",
                    f"Incident '{incident_id}' modified concurrently.",
                )
        audit_store.append_in_tx(conn, (event,))

    return {
        "plan_id": payload.plan_id,
        "approval_id": approval_id,
        "approval_state": new_approval_state,
        "incident_status": new_inc_status.value,
        "event_id": event_id,
    }


@router.post("/actions")
async def execute_action(
    incident_id: str,
    request: Request,
    principal: Annotated[
        Principal,
        Depends(
            require_permission(
                "action:execute_approved",
                extra_roles=(Role.SRE,),
            )
        ),
    ],
) -> JSONResponse:
    """Enqueue idempotent remediation action (202), replay (200), or refuse (409)."""
    payload = await parse_json_body(request, ExecuteActionPayload)
    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    repo = IncidentRepository(db, audit_store=audit_store)
    outbox = OutboxRepository(db)

    # Step 2: Identifier resolution (404 before idempotency/state)
    incident = repo.get_incident(incident_id)
    if incident is None:
        raise NotFoundError(
            "Incident not found.",
            f"Unknown incident '{incident_id}'; never substituting another ID.",
        )

    # Step 3: Idempotency check BEFORE state preconditions (returns 200 even if RESOLVED)
    with db.connection() as conn:
        existing_action = conn.execute(
            text(
                """
                SELECT id, plan_id, incident_id, action, target, args, args_digest,
                       idempotency_key, execution_state, outcome_payload
                FROM remediation_actions
                WHERE idempotency_key = :idem_key
                """
            ),
            {"idem_key": payload.idempotency_key},
        ).first()

    if existing_action is not None:
        m = existing_action._mapping
        if (
            str(m["incident_id"]) != incident_id
            or str(m["action"]) != payload.action
            or str(m["target"]) != payload.target
        ):
            raise ConflictError(
                "Idempotency key reuse with conflicting target or action.",
                f"idempotency_key '{payload.idempotency_key}' already bound to a different op.",
            )
        if payload.args is not None:
            req_digest = repo_args_digest(payload.action, payload.target, payload.args)
            if req_digest != str(m["args_digest"]):
                raise ConflictError(
                    "Idempotency key reuse with conflicting arguments.",
                    f"idempotency_key '{payload.idempotency_key}' args_digest mismatch.",
                )

        exec_state = str(m["execution_state"])
        if exec_state in {"EXECUTED", "QUEUED"}:
            replay_event = DomainEvent(
                event_id=f"EVT-{uuid.uuid4().hex[:12].upper()}",
                stream_id=incident_id,
                sequence=_next_stream_seq(audit_store, incident_id),
                entity_id=incident_id,
                event_type=HistoryEventType.ACTION_REPLAYED,
                stage="remediate",
                actor=payload.actor,
                role=principal.role,
                timestamp=datetime.now(UTC),
                note=f"Idempotent replay of {m['id']} ({payload.idempotency_key})",
                after_value={"action_id": str(m["id"]), "execution_state": exec_state},
            )
            audit_store.append_event(replay_event)
            with db.connection() as conn:
                job_row = conn.execute(
                    text("SELECT id FROM outbox_jobs WHERE dispatch_key = :dk"),
                    {"dk": f"action:{m['id']}:{payload.idempotency_key}"},
                ).first()
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content={
                    "action_id": str(m["id"]),
                    "idempotency_key": payload.idempotency_key,
                    "status": exec_state,
                    "replayed": True,
                    "outbox_job_id": str(job_row[0]) if job_row else "",
                    "original_outcome": m["outcome_payload"],
                },
            )

    # Resolve plan and action rows for safety evaluation
    with db.connection() as conn:
        plan_row = conn.execute(
            text(
                "SELECT id, approval_state FROM remediation_plans "
                "WHERE id = :plan_id AND incident_id = :incident_id"
            ),
            {"plan_id": payload.plan_id, "incident_id": incident_id},
        ).first()
        if plan_row is None:
            raise NotFoundError(
                "Remediation plan not found.",
                f"Unknown plan '{payload.plan_id}' for incident '{incident_id}'.",
            )
        act_row = conn.execute(
            text(
                """
                SELECT id, ladder_level, action, target, args, args_digest,
                       idempotency_class, reversibility, blast_radius,
                       precondition_version, execution_state
                FROM remediation_actions
                WHERE id = :action_id AND plan_id = :plan_id
                """
            ),
            {"action_id": payload.action_id, "plan_id": payload.plan_id},
        ).first()
        if act_row is None:
            raise NotFoundError(
                "Remediation action not found.",
                f"Unknown action '{payload.action_id}' in plan '{payload.plan_id}'.",
            )

        now = datetime.now(UTC)
        apr_row = conn.execute(
            text(
                """
                SELECT id, plan_id, action_id, args_digest, decision,
                       approver_actor, approver_role, rationale, decided_at, expires_at
                FROM approvals
                WHERE plan_id = :plan_id
                  AND (action_id IS NULL OR action_id = :action_id)
                  AND expires_at > :now
                ORDER BY decided_at DESC
                LIMIT 1
                """
            ),
            {"plan_id": payload.plan_id, "action_id": payload.action_id, "now": now},
        ).first()

    am = act_row._mapping
    action_args = dict(payload.args) if payload.args is not None else dict(am["args"])
    domain_action = RemediationAction(
        action_id=payload.action_id,
        ladder_level=LadderLevel(str(am["ladder_level"])),
        action=payload.action,
        target=payload.target,
        args=action_args,
        idempotency_class=IdempotencyClass(str(am["idempotency_class"])),
        reversibility=Reversibility(str(am["reversibility"])),
        blast_radius_services=tuple(str(s) for s in (am["blast_radius"] or ())),
        precondition_version=_parse_int_or_none(am["precondition_version"]),
        idempotency_key=payload.idempotency_key,
    )
    approval_rec: ApprovalRecord | None = None
    if apr_row is not None:
        apm = apr_row._mapping
        approval_rec = ApprovalRecord(
            approval_id=str(apm["id"]),
            plan_id=str(apm["plan_id"]),
            action_id=str(apm["action_id"]) if apm["action_id"] is not None else None,
            decision=ApprovalDecision(str(apm["decision"])),
            args_digest=str(apm["args_digest"]),
            actor=str(apm["approver_actor"]),
            role=Role(str(apm["approver_role"])),
            rationale=str(apm["rationale"]),
            decided_at=_ensure_utc(apm["decided_at"]),
        )

    # Step 4: SafetyChain authorization & approval checks (409 + action_refused on failure)
    rev, ctrl_state = _load_target_revision(db, payload.target)
    via_saga = payload.action in {"open_revert_pr", "open_compensating_pr"}
    verdict = SafetyChain().evaluate(
        SafetyContext(
            action=domain_action,
            incident=incident,
            target_revision=rev,
            controller_state=ControllerState(
                self_heal_enabled=ctrl_state.self_heal_enabled,
                controller_name=ctrl_state.controller_name,
                via_git_pr_saga=via_saga,
            ),
            autonomy_level=incident.autonomy_level,
            approval=approval_rec,
            clock_now=now,
        )
    )
    if not verdict.allowed and verdict.blocking_guard is not None:
        guard = verdict.blocking_guard
        _record_refusal_event(
            audit_store=audit_store,
            incident_id=incident_id,
            actor=payload.actor,
            role=principal.role,
            note=f"Action {payload.action_id} refused by {guard.guard_name}: {guard.message}",
            after_value={
                "action_id": payload.action_id,
                "guard": guard.guard_name,
                "error_code": guard.code.value if guard.code else "INVALID_STATE_TRANSITION",
                "idempotency_key": payload.idempotency_key,
            },
        )
        _raise_safety_error(guard.code, guard.message, guard.detail)

    # Step 5: State preconditions (409 INVALID_STATE_TRANSITION)
    if incident.status != IncidentStatus.EXECUTING:
        try:
            IncidentStateMachine.transition(
                incident,
                IncidentStatus.EXECUTING,
                TransitionContext(actor=payload.actor, reason="Enqueue remediation action"),
            )
        except InvalidStateTransitionError as exc:
            _record_refusal_event(
                audit_store=audit_store,
                incident_id=incident_id,
                actor=payload.actor,
                role=principal.role,
                note=f"Action {payload.action_id} refused: {exc.message}",
                after_value={"action_id": payload.action_id, "status": incident.status.value},
            )
            raise

    job_id = f"JOB-{uuid.uuid4().hex[:10].upper()}"
    dispatch_key = f"action:{payload.action_id}:{payload.idempotency_key}"
    queued_event_id = f"EVT-{uuid.uuid4().hex[:12].upper()}"
    queued_event = DomainEvent(
        event_id=queued_event_id,
        stream_id=incident_id,
        sequence=_next_stream_seq(audit_store, incident_id),
        entity_id=incident_id,
        event_type=HistoryEventType.STAGE_TRANSITIONED,
        stage="remediate",
        actor=payload.actor,
        role=principal.role,
        timestamp=now,
        note=f"Queued action {payload.action_id} ({payload.action} on {payload.target})",
        before_value={"status": incident.status.value},
        after_value={"status": IncidentStatus.EXECUTING.value, "action_id": payload.action_id},
    )

    with db.transaction() as conn:
        conn.execute(
            text(
                """
                UPDATE remediation_actions
                SET execution_state = 'QUEUED',
                    idempotency_key = :idem_key,
                    args = CAST(:args AS jsonb),
                    args_digest = :digest
                WHERE id = :action_id
                """
            ),
            {
                "action_id": payload.action_id,
                "idem_key": payload.idempotency_key,
                "args": json.dumps(action_args),
                "digest": repo_args_digest(payload.action, payload.target, action_args),
            },
        )
        if incident.status != IncidentStatus.EXECUTING:
            res = conn.execute(
                text(
                    "UPDATE incidents SET status = 'EXECUTING', version = version + 1, "
                    "updated_at = now() WHERE id = :id AND version = :ver"
                ),
                {"id": incident_id, "ver": incident.version},
            )
            if int(res.rowcount or 0) == 0:
                raise ConflictError(
                    "Optimistic concurrency conflict on incident.",
                    f"Incident '{incident_id}' modified concurrently.",
                )
        audit_store.append_in_tx(conn, (queued_event,))
        outbox.enqueue_in_tx(
            conn,
            job_id=job_id,
            dispatch_key=dispatch_key,
            job_type="execute_action",
            event_id=queued_event_id,
            payload={
                "incident_id": incident_id,
                "plan_id": payload.plan_id,
                "action_id": payload.action_id,
                "action": payload.action,
                "target": payload.target,
                "args": action_args,
                "idempotency_key": payload.idempotency_key,
                "actor": payload.actor,
            },
        )

    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "action_id": payload.action_id,
            "idempotency_key": payload.idempotency_key,
            "status": "QUEUED",
            "replayed": False,
            "outbox_job_id": job_id,
            "original_outcome": None,
        },
    )


@router.post("/verification")
async def submit_verification(
    incident_id: str,
    request: Request,
    principal: Annotated[
        Principal,
        Depends(
            require_permission(
                "incident:verify",
                extra_roles=(Role.PLATFORM_ENGINEER,),
            )
        ),
    ],
) -> dict[str, Any]:
    """Evaluate R12 independent cause_removed vs symptom_resolved verification (200)."""
    payload = await parse_json_body(request, SubmitVerificationPayload)
    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    repo = IncidentRepository(db, audit_store=audit_store)

    incident = repo.get_incident(incident_id)
    if incident is None:
        raise NotFoundError(
            "Incident not found.",
            f"Unknown incident '{incident_id}'; never substituting another ID.",
        )

    if incident.status not in {IncidentStatus.EXECUTING, IncidentStatus.VERIFYING}:
        raise InvalidStateTransitionError(
            f"Cannot verify incident in status {incident.status.value}.",
            f"Incident '{incident_id}' must be EXECUTING or VERIFYING to record verification.",
        )

    # Normalize coverage_pct: DB stores 0..100, verify_recovery expects 0..1 ratio
    cov_ratio = (
        payload.coverage_pct / Decimal("100")
        if payload.coverage_pct > Decimal("1")
        else payload.coverage_pct
    )
    cov_pct_db = (
        payload.coverage_pct * Decimal("100")
        if payload.coverage_pct <= Decimal("1")
        else payload.coverage_pct
    )

    outcome = verify_recovery(
        before_sli=payload.before_sli,
        after_sli=payload.after_sli,
        cause_removed=payload.cause_removed,
        hold_seconds=payload.hold_seconds,
        coverage_pct=cov_ratio,
        retry_amplification=payload.retry_amplification,
        min_hold_seconds=payload.min_hold_seconds,
        min_coverage_pct=payload.min_coverage_pct,
        target_sli=payload.target_sli,
    )
    # Honor explicit symptom_resolved=False even if after_sli matched target
    symptom_ok = payload.symptom_resolved and outcome.symptom_resolved
    next_status = outcome.next_status

    now = datetime.now(UTC)
    ver_id = f"VER-{uuid.uuid4().hex[:10].upper()}"
    event_id = f"EVT-{uuid.uuid4().hex[:12].upper()}"
    ver_record = VerificationRecord(
        verification_id=ver_id,
        incident_id=incident_id,
        cause_removed=outcome.cause_removed,
        symptom_resolved=symptom_ok,
        hold_seconds=payload.hold_seconds,
        coverage_pct=cov_pct_db,
        before_sli=payload.before_sli,
        after_sli=payload.after_sli,
        metastable_storm_detected=outcome.metastable_storm_detected,
        verified_at=now,
        actor=payload.actor,
    )
    repo.save_verification(ver_record)

    ev = DomainEvent(
        event_id=event_id,
        stream_id=incident_id,
        sequence=_next_stream_seq(audit_store, incident_id),
        entity_id=incident_id,
        event_type=HistoryEventType.RECOVERY_VERIFIED,
        stage="verify",
        actor=payload.actor,
        role=principal.role,
        timestamp=now,
        note=payload.note or outcome.reason,
        before_value={"status": incident.status.value},
        after_value={
            "status": next_status.value,
            "cause_removed": outcome.cause_removed,
            "symptom_resolved": symptom_ok,
            "metastable_storm_detected": outcome.metastable_storm_detected,
            "proposed_next_step": (
                outcome.proposed_next_step.value if outcome.proposed_next_step else None
            ),
        },
    )
    repo.update_incident_cas(
        incident_id=incident_id,
        expected_version=incident.version,
        status=next_status,
        audit_event=ev,
    )

    return {
        "verification_id": ver_id,
        "incident_id": incident_id,
        "status": next_status.value,
        "cause_removed": outcome.cause_removed,
        "symptom_resolved": symptom_ok,
        "metastable_storm_detected": outcome.metastable_storm_detected,
        "proposed_next_step": (
            outcome.proposed_next_step.value if outcome.proposed_next_step else None
        ),
        "event_id": event_id,
    }


@router.post("/closure")
async def close_incident(
    incident_id: str,
    request: Request,
    principal: Annotated[
        Principal,
        Depends(
            require_permission(
                "incident:close",
                extra_roles=(Role.PLATFORM_ENGINEER,),
            )
        ),
    ],
) -> dict[str, Any]:
    """Close verified incident to RESOLVED, or refuse 409 VERIFICATION_REQUIRED."""
    payload = await parse_json_body(request, CloseIncidentPayload)
    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    repo = IncidentRepository(db, audit_store=audit_store)

    incident = repo.get_incident(incident_id)
    if incident is None:
        raise NotFoundError(
            "Incident not found.",
            f"Unknown incident '{incident_id}'; never substituting another ID.",
        )

    with db.connection() as conn:
        ver_row = conn.execute(
            text(
                """
                SELECT id, cause_removed, symptom_resolved
                FROM verifications
                WHERE incident_id = :incident_id
                  AND cause_removed = true
                  AND symptom_resolved = true
                ORDER BY created_at DESC
                LIMIT 1
                """
            ),
            {"incident_id": incident_id},
        ).first()

    verified_recovery = ver_row is not None
    try:
        IncidentStateMachine.transition(
            incident,
            IncidentStatus.RESOLVED,
            TransitionContext(
                actor=payload.actor,
                reason=payload.note,
                verified_recovery=verified_recovery,
                human_closure_recorded=True,
            ),
        )
    except (VerificationRequiredError, InvalidStateTransitionError) as exc:
        _record_refusal_event(
            audit_store=audit_store,
            incident_id=incident_id,
            actor=payload.actor,
            role=principal.role,
            note=f"Closure refused: {exc.message}",
            after_value={"error": exc.code.value, "status": incident.status.value},
        )
        raise

    now = datetime.now(UTC)
    event_id = f"EVT-{uuid.uuid4().hex[:12].upper()}"
    consumed = (
        payload.error_budget_consumed
        if payload.error_budget_consumed is not None
        else incident.error_budget_consumed
    )
    ev = DomainEvent(
        event_id=event_id,
        stream_id=incident_id,
        sequence=_next_stream_seq(audit_store, incident_id),
        entity_id=incident_id,
        event_type=HistoryEventType.INCIDENT_RESOLVED,
        stage="verify",
        actor=payload.actor,
        role=principal.role,
        timestamp=now,
        note=payload.note,
        before_value={"status": incident.status.value},
        after_value={
            "status": IncidentStatus.RESOLVED.value,
            "error_budget_consumed": str(consumed),
            "recovery_summary": payload.recovery_summary or payload.note,
        },
    )

    with db.transaction() as conn:
        res = conn.execute(
            text(
                """
                UPDATE incidents
                SET status = 'RESOLVED',
                    error_budget_consumed = :consumed,
                    version = version + 1,
                    updated_at = now()
                WHERE id = :id AND version = :ver
                """
            ),
            {"id": incident_id, "ver": incident.version, "consumed": consumed},
        )
        if int(res.rowcount or 0) == 0:
            raise ConflictError(
                "Optimistic concurrency conflict on incident.",
                f"Incident '{incident_id}' modified concurrently.",
            )
        audit_store.append_in_tx(conn, (ev,))

    return {
        "incident_id": incident_id,
        "status": IncidentStatus.RESOLVED.value,
        "error_budget_consumed": str(consumed),
        "closure_event_id": event_id,
        "event_id": event_id,
    }

"""PostgreSQL repositories with optimistic locking, SLO history, and idempotent actions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection, Row
from sqlalchemy.exc import IntegrityError

from app.adapters.storage.audit_store import ConflictError, PostgresAuditStore
from app.adapters.storage.crypto import EncryptedBlob, FieldEncryptor
from app.adapters.storage.postgres import PostgresDatabase
from app.core.domain.enums import (
    ApprovalDecision,
    AutonomyLevel,
    BudgetingStrategy,
    DecisionState,
    IdempotencyClass,
    IncidentStatus,
    LadderLevel,
    Reversibility,
    Role,
    Severity,
)
from app.core.domain.errors import NotFoundError
from app.core.domain.incident_models import (
    ApprovalRecord,
    Incident,
    OperatorCorrection,
    RemediationAction,
    RemediationPlan,
    VerificationRecord,
)
from app.core.domain.models import ServiceNode
from app.core.domain.slo_models import BurnTierConfig, ExclusionRule, SLOConfig
from app.core.events.types import DomainEvent


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def compute_args_digest(action: str, target: str, args: dict[str, Any]) -> str:
    """Canonical SHA-256 hex digest binding (action, target, args)."""
    canonical = json.dumps(
        {"action": action, "target": target, "args": args},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ActionReservationResult:
    """Result of atomic idempotency reservation or replay check."""

    action_id: str
    replayed: bool
    execution_state: str
    args_digest: str
    outcome_payload: dict[str, Any] | None = None
    external_op_ref: str | None = None


@dataclass(frozen=True, slots=True)
class PersistedAttribution:
    """Stored attribution record."""

    id: str
    incident_id: str
    object_kind: str | None
    object_name: str | None
    field: str | None
    previous_value: str | None
    current_value: str | None
    change_event: str | None
    evidence_ids: tuple[str, ...]
    ruled_out: tuple[str, ...]
    candidates: tuple[dict[str, Any], ...]
    sources_searched: tuple[str, ...]
    missing_evidence: tuple[str, ...]
    operator_question: str | None
    actor: str
    is_confirmed: bool
    created_at: datetime


@dataclass(frozen=True, slots=True)
class DemoActorRecord:
    """Seeded RBAC demo principal."""

    actor_id: str
    role: Role
    display_name: str
    owned_teams: tuple[str, ...]


def _row_to_incident(row: Row[Any]) -> Incident:
    m = row._mapping
    return Incident(
        id=str(m["id"]),
        service=str(m["service_id"]),
        summary=str(m["summary"]),
        severity=Severity(str(m["severity"])),
        severity_reason=str(m["severity_reason"]),
        status=IncidentStatus(str(m["status"])),
        decision_state=DecisionState(str(m["decision_state"])),
        autonomy_level=AutonomyLevel(str(m["autonomy_level"])),
        error_budget_consumed=Decimal(str(m["error_budget_consumed"])),
        error_budget_remaining=Decimal(str(m["error_budget_remaining"])),
        version=int(m["version"]),
        created_at=_ensure_utc(m["created_at"]),
        updated_at=_ensure_utc(m["updated_at"]),
    )


def _row_to_slo(row: Row[Any]) -> SLOConfig:
    m = row._mapping
    raw_tiers = list(m["page_windows"] or [])
    tiers = tuple(
        BurnTierConfig(
            tier=int(item["tier"]),
            name=str(item["name"]),
            long_window_minutes=int(item["long_window_minutes"]),
            short_window_minutes=int(item["short_window_minutes"]),
            burn_rate_threshold=Decimal(str(item["burn_rate_threshold"])),
            severity_hint=Severity(str(item["severity_hint"])),
        )
        for item in raw_tiers
    )
    raw_exclusions = m["exclusions"]
    exclusions_list: list[ExclusionRule] = []
    if isinstance(raw_exclusions, list):
        for item in raw_exclusions:
            exclusions_list.append(
                ExclusionRule(
                    id=str(item["id"]),
                    description=str(item.get("description", item["id"])),
                    field=str(item["field"]),
                    operator=str(item["operator"]),
                    value=item["value"],
                    enabled=bool(item.get("enabled", True)),
                )
            )
    elif isinstance(raw_exclusions, dict):
        for key, val in raw_exclusions.items():
            exclusions_list.append(
                ExclusionRule(
                    id=str(key),
                    description=str(key),
                    field=str(key),
                    operator="eq",
                    value=bool(val),
                    enabled=bool(val),
                )
            )

    return SLOConfig(
        id=str(m["id"]),
        service=str(m["service"]),
        objective=Decimal(str(m["objective"])),
        window_days=int(m["window_days"]),
        budgeting_strategy=BudgetingStrategy(str(m["strategy"])),
        burn_tiers=tiers,
        exclusions=tuple(exclusions_list),
        latency_target_ms=int(m["latency_target_ms"]),
        low_traffic_min_requests=int(m["low_traffic_min_requests"]),
        version=int(m["config_version"]),
    )


def _slo_snapshot_dict(config: SLOConfig) -> dict[str, Any]:
    return {
        "id": config.id,
        "service": config.service,
        "objective": str(config.objective),
        "window_days": config.window_days,
        "strategy": config.budgeting_strategy.value,
        "latency_target_ms": config.latency_target_ms,
        "low_traffic_min_requests": config.low_traffic_min_requests,
        "config_version": config.version,
        "page_windows": [
            {
                "tier": t.tier,
                "name": t.name,
                "long_window_minutes": t.long_window_minutes,
                "short_window_minutes": t.short_window_minutes,
                "burn_rate_threshold": str(t.burn_rate_threshold),
                "severity_hint": t.severity_hint.value,
            }
            for t in config.burn_tiers
        ],
        "exclusions": [
            {
                "id": ex.id,
                "description": ex.description,
                "field": ex.field,
                "operator": ex.operator,
                "value": ex.value,
                "enabled": ex.enabled,
            }
            for ex in config.exclusions
        ],
    }


class ServiceRepository:
    """Repository for baseline services, topology edges, and demo actors."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def list_services(self, *, run_scope: str = "default") -> list[ServiceNode]:
        """Load services and outgoing dependency callee IDs for run_scope."""
        with self._db.connection() as conn:
            svc_rows = conn.execute(
                text(
                    """
                    SELECT id, name, owning_team, on_edge_path, control_plane_objects
                    FROM services
                    ORDER BY id ASC
                    """
                )
            ).fetchall()
            dep_rows = conn.execute(
                text(
                    """
                    SELECT caller_service_id, callee_service_id
                    FROM service_dependencies
                    WHERE run_scope = :run_scope
                    ORDER BY id ASC
                    """
                ),
                {"run_scope": run_scope},
            ).fetchall()

        deps_by_caller: dict[str, list[str]] = {}
        for dep in dep_rows:
            caller = str(dep._mapping["caller_service_id"])
            callee = str(dep._mapping["callee_service_id"])
            deps_by_caller.setdefault(caller, [])
            if callee not in deps_by_caller[caller]:
                deps_by_caller[caller].append(callee)

        return [
            ServiceNode(
                id=str(row._mapping["id"]),
                name=str(row._mapping["name"]),
                owning_team=str(row._mapping["owning_team"]),
                on_edge_path=bool(row._mapping["on_edge_path"]),
                dependencies=tuple(deps_by_caller.get(str(row._mapping["id"]), ())),
                control_plane_objects=tuple(
                    str(item) for item in (row._mapping["control_plane_objects"] or ())
                ),
            )
            for row in svc_rows
        ]

    def list_demo_actors(self) -> list[DemoActorRecord]:
        """Return all seeded RBAC demo actors."""
        with self._db.connection() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT actor_id, role, display_name, owned_teams
                    FROM demo_actors
                    ORDER BY actor_id ASC
                    """
                )
            ).fetchall()
        return [
            DemoActorRecord(
                actor_id=str(r._mapping["actor_id"]),
                role=Role(str(r._mapping["role"])),
                display_name=str(r._mapping["display_name"]),
                owned_teams=tuple(str(t) for t in (r._mapping["owned_teams"] or ())),
            )
            for r in rows
        ]


class SloRepository:
    """Repository for slo_configs and immutable slo_config_history."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def get_by_service(self, service: str) -> SLOConfig | None:
        with self._db.connection() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT id, service, objective, window_days, exclusions,
                           page_burn_rate, page_windows, latency_target_ms,
                           low_traffic_min_requests, strategy, config_version
                    FROM slo_configs
                    WHERE service = :service
                    """
                ),
                {"service": service},
            ).first()
        return _row_to_slo(row) if row is not None else None

    def list_all(self) -> list[SLOConfig]:
        with self._db.connection() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT id, service, objective, window_days, exclusions,
                           page_burn_rate, page_windows, latency_target_ms,
                           low_traffic_min_requests, strategy, config_version
                    FROM slo_configs
                    ORDER BY service ASC
                    """
                )
            ).fetchall()
        return [_row_to_slo(r) for r in rows]

    def get_history(self, slo_id: str) -> list[dict[str, Any]]:
        """Return immutable historical snapshots ordered by config_version ASC."""
        with self._db.connection() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT slo_id, config_version, config_snapshot, changed_by, effective_at
                    FROM slo_config_history
                    WHERE slo_id = :slo_id
                    ORDER BY config_version ASC
                    """
                ),
                {"slo_id": slo_id},
            ).fetchall()
        return [
            {
                "slo_id": str(r._mapping["slo_id"]),
                "config_version": int(r._mapping["config_version"]),
                "config_snapshot": dict(r._mapping["config_snapshot"]),
                "changed_by": str(r._mapping["changed_by"]),
                "effective_at": _ensure_utc(r._mapping["effective_at"]),
            }
            for r in rows
        ]

    def update_slo(
        self,
        updated: SLOConfig,
        *,
        expected_version: int,
        changed_by: str,
    ) -> SLOConfig:
        """Atomically update slo_configs with version check and append slo_config_history."""
        snapshot = _slo_snapshot_dict(
            SLOConfig(
                id=updated.id,
                service=updated.service,
                objective=updated.objective,
                window_days=updated.window_days,
                budgeting_strategy=updated.budgeting_strategy,
                burn_tiers=updated.burn_tiers,
                exclusions=updated.exclusions,
                latency_target_ms=updated.latency_target_ms,
                low_traffic_min_requests=updated.low_traffic_min_requests,
                version=expected_version + 1,
            )
        )
        tier_one_rate = (
            updated.burn_tiers[0].burn_rate_threshold
            if updated.burn_tiers
            else Decimal("14.4")
        )

        with self._db.transaction() as conn:
            row = conn.execute(
                text(
                    """
                    UPDATE slo_configs
                    SET objective = :objective,
                        window_days = :window_days,
                        exclusions = CAST(:exclusions AS jsonb),
                        page_burn_rate = :page_burn_rate,
                        page_windows = CAST(:page_windows AS jsonb),
                        latency_target_ms = :latency_target_ms,
                        low_traffic_min_requests = :low_traffic_min_requests,
                        strategy = :strategy,
                        config_version = config_version + 1,
                        updated_at = now()
                    WHERE service = :service AND config_version = :expected_version
                    RETURNING id, service, objective, window_days, exclusions,
                              page_burn_rate, page_windows, latency_target_ms,
                              low_traffic_min_requests, strategy, config_version
                    """
                ),
                {
                    "service": updated.service,
                    "expected_version": expected_version,
                    "objective": updated.objective,
                    "window_days": updated.window_days,
                    "exclusions": json.dumps(snapshot["exclusions"]),
                    "page_burn_rate": tier_one_rate,
                    "page_windows": json.dumps(snapshot["page_windows"]),
                    "latency_target_ms": updated.latency_target_ms,
                    "low_traffic_min_requests": updated.low_traffic_min_requests,
                    "strategy": updated.budgeting_strategy.value,
                },
            ).first()

            if row is None:
                exists = conn.execute(
                    text("SELECT config_version FROM slo_configs WHERE service = :service"),
                    {"service": updated.service},
                ).first()
                if exists is None:
                    raise NotFoundError(
                        "SLO config not found.",
                        f"No SLO config exists for service '{updated.service}'.",
                    )
                raise ConflictError(
                    "Optimistic concurrency conflict on SLO config.",
                    f"SLO for '{updated.service}' expected version {expected_version}, "
                    f"found {int(exists[0])}.",
                )

            persisted = _row_to_slo(row)
            conn.execute(
                text(
                    """
                    INSERT INTO slo_config_history (
                        slo_id, config_version, config_snapshot, changed_by
                    )
                    VALUES (
                        :slo_id, :config_version, CAST(:config_snapshot AS jsonb), :changed_by
                    )
                    """
                ),
                {
                    "slo_id": persisted.id,
                    "config_version": persisted.version,
                    "config_snapshot": json.dumps(snapshot),
                    "changed_by": changed_by,
                },
            )
            return persisted


class IncidentRepository:
    """Repository for incidents, plans, idempotent actions, approvals, and corrections."""

    def __init__(
        self,
        db: PostgresDatabase,
        audit_store: PostgresAuditStore | None = None,
        encryptor: FieldEncryptor | None = None,
    ) -> None:
        self._db = db
        self._audit_store = audit_store
        self._encryptor = encryptor

    def create_incident(
        self,
        incident: Incident,
        *,
        source_incident_id: str | None = None,
        run_id: str | None = None,
        parent_incident_id: str | None = None,
        blast_radius: dict[str, Any] | None = None,
        attributed_cause: dict[str, Any] | None = None,
        audit_event: DomainEvent | None = None,
    ) -> Incident:
        """Persist a new incident and optional initial audit event atomically."""
        with self._db.transaction() as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO incidents (
                        id, source_incident_id, run_id, service_id, summary,
                        severity, severity_reason, status, decision_state,
                        autonomy_level, kill_switch_active, attributed_cause,
                        blast_radius, error_budget_consumed, error_budget_remaining,
                        parent_incident_id, version, created_at, updated_at
                    )
                    VALUES (
                        :id, :source_incident_id, :run_id, :service_id, :summary,
                        :severity, :severity_reason, :status, :decision_state,
                        :autonomy_level, false, CAST(:attributed_cause AS jsonb),
                        CAST(:blast_radius AS jsonb), :error_budget_consumed,
                        :error_budget_remaining, :parent_incident_id, :version,
                        :created_at, :updated_at
                    )
                    RETURNING id, service_id, summary, severity, severity_reason,
                              status, decision_state, autonomy_level,
                              error_budget_consumed, error_budget_remaining,
                              version, created_at, updated_at
                    """
                ),
                {
                    "id": incident.id,
                    "source_incident_id": source_incident_id,
                    "run_id": run_id,
                    "service_id": incident.service,
                    "summary": incident.summary,
                    "severity": incident.severity.value,
                    "severity_reason": incident.severity_reason,
                    "status": incident.status.value,
                    "decision_state": incident.decision_state.value,
                    "autonomy_level": incident.autonomy_level.value,
                    "attributed_cause": (
                        json.dumps(attributed_cause) if attributed_cause is not None else None
                    ),
                    "blast_radius": json.dumps(blast_radius or {}),
                    "error_budget_consumed": incident.error_budget_consumed,
                    "error_budget_remaining": incident.error_budget_remaining,
                    "parent_incident_id": parent_incident_id,
                    "version": incident.version,
                    "created_at": _ensure_utc(incident.created_at),
                    "updated_at": _ensure_utc(incident.updated_at),
                },
            ).one()
            if audit_event is not None:
                if self._audit_store is None:
                    raise RuntimeError("audit_store is required when audit_event is provided.")
                self._audit_store.append_in_tx(conn, (audit_event,))
        return _row_to_incident(row)

    def get_incident(self, incident_id: str) -> Incident | None:
        with self._db.connection() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT id, service_id, summary, severity, severity_reason,
                           status, decision_state, autonomy_level,
                           error_budget_consumed, error_budget_remaining,
                           version, created_at, updated_at
                    FROM incidents
                    WHERE id = :id
                    """
                ),
                {"id": incident_id},
            ).first()
        return _row_to_incident(row) if row is not None else None

    def get_by_source_id(self, run_id: str, source_incident_id: str) -> Incident | None:
        with self._db.connection() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT id, service_id, summary, severity, severity_reason,
                           status, decision_state, autonomy_level,
                           error_budget_consumed, error_budget_remaining,
                           version, created_at, updated_at
                    FROM incidents
                    WHERE run_id = :run_id AND source_incident_id = :source_incident_id
                    """
                ),
                {"run_id": run_id, "source_incident_id": source_incident_id},
            ).first()
        return _row_to_incident(row) if row is not None else None

    def update_incident_cas(
        self,
        *,
        incident_id: str,
        expected_version: int,
        status: IncidentStatus | None = None,
        decision_state: DecisionState | None = None,
        severity: Severity | None = None,
        severity_reason: str | None = None,
        autonomy_level: AutonomyLevel | None = None,
        kill_switch_active: bool | None = None,
        attributed_cause: dict[str, Any] | None = None,
        audit_event: DomainEvent | None = None,
    ) -> Incident:
        """Update incident with atomic optimistic version check (`ConflictError` on stale)."""
        with self._db.transaction() as conn:
            row = conn.execute(
                text(
                    """
                    UPDATE incidents
                    SET status = COALESCE(:status, status),
                        decision_state = COALESCE(:decision_state, decision_state),
                        severity = COALESCE(:severity, severity),
                        severity_reason = COALESCE(:severity_reason, severity_reason),
                        autonomy_level = COALESCE(:autonomy_level, autonomy_level),
                        kill_switch_active = COALESCE(:kill_switch_active, kill_switch_active),
                        attributed_cause = COALESCE(
                            CAST(:attributed_cause AS jsonb),
                            attributed_cause
                        ),
                        version = version + 1,
                        updated_at = now()
                    WHERE id = :id AND version = :expected_version
                    RETURNING id, service_id, summary, severity, severity_reason,
                              status, decision_state, autonomy_level,
                              error_budget_consumed, error_budget_remaining,
                              version, created_at, updated_at
                    """
                ),
                {
                    "id": incident_id,
                    "expected_version": expected_version,
                    "status": status.value if status is not None else None,
                    "decision_state": (
                        decision_state.value if decision_state is not None else None
                    ),
                    "severity": severity.value if severity is not None else None,
                    "severity_reason": severity_reason,
                    "autonomy_level": (
                        autonomy_level.value if autonomy_level is not None else None
                    ),
                    "kill_switch_active": kill_switch_active,
                    "attributed_cause": (
                        json.dumps(attributed_cause) if attributed_cause is not None else None
                    ),
                },
            ).first()

            if row is None:
                exists = conn.execute(
                    text("SELECT version FROM incidents WHERE id = :id"),
                    {"id": incident_id},
                ).first()
                if exists is None:
                    raise NotFoundError(
                        "Incident not found.",
                        f"Unknown incident '{incident_id}'.",
                    )
                raise ConflictError(
                    "Optimistic concurrency conflict on incident.",
                    f"Incident '{incident_id}' expected version {expected_version}, "
                    f"found {int(exists[0])}.",
                )

            if audit_event is not None:
                if self._audit_store is None:
                    raise RuntimeError("audit_store is required when audit_event is provided.")
                self._audit_store.append_in_tx(conn, (audit_event,))

        return _row_to_incident(row)

    def save_plan(
        self,
        plan: RemediationPlan,
        *,
        safety_verdict: dict[str, Any] | None = None,
    ) -> None:
        """Persist remediation_plans row and child remediation_actions atomically."""
        highest_ladder = (
            plan.actions[-1].ladder_level.value
            if plan.actions
            else LadderLevel.ESCALATE.value
        )
        with self._db.transaction() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO remediation_plans (
                        id, incident_id, ladder_level, approval_state,
                        safety_verdict, created_at
                    )
                    VALUES (
                        :id, :incident_id, :ladder_level, :approval_state,
                        CAST(:safety_verdict AS jsonb), :created_at
                    )
                    """
                ),
                {
                    "id": plan.plan_id,
                    "incident_id": plan.incident_id,
                    "ladder_level": highest_ladder,
                    "approval_state": plan.status,
                    "safety_verdict": json.dumps(safety_verdict or {}),
                    "created_at": _ensure_utc(plan.created_at),
                },
            )
            for action in plan.actions:
                self._insert_action_in_tx(
                    conn,
                    plan_id=plan.plan_id,
                    incident_id=plan.incident_id,
                    action=action,
                    requires_approval=plan.requires_approval,
                )

    def _insert_action_in_tx(
        self,
        conn: Connection,
        *,
        plan_id: str,
        incident_id: str,
        action: RemediationAction,
        requires_approval: bool,
    ) -> None:
        args_digest = compute_args_digest(action.action, action.target, action.args)
        idem_key = action.idempotency_key or f"{incident_id}:{action.action_id}:{args_digest[:16]}"
        conn.execute(
            text(
                """
                INSERT INTO remediation_actions (
                    id, plan_id, incident_id, ladder_level, action, target,
                    args, args_digest, idempotency_key, idempotency_class,
                    reversibility, blast_radius, requires_approval,
                    precondition_version, execution_state
                )
                VALUES (
                    :id, :plan_id, :incident_id, :ladder_level, :action, :target,
                    CAST(:args AS jsonb), :args_digest, :idempotency_key, :idempotency_class,
                    :reversibility, CAST(:blast_radius AS jsonb), :requires_approval,
                    :precondition_version, 'PROPOSED'
                )
                """
            ),
            {
                "id": action.action_id,
                "plan_id": plan_id,
                "incident_id": incident_id,
                "ladder_level": action.ladder_level.value,
                "action": action.action,
                "target": action.target,
                "args": json.dumps(action.args),
                "args_digest": args_digest,
                "idempotency_key": idem_key,
                "idempotency_class": action.idempotency_class.value,
                "reversibility": action.reversibility.value,
                "blast_radius": json.dumps(list(action.blast_radius_services)),
                "requires_approval": requires_approval,
                "precondition_version": (
                    str(action.precondition_version)
                    if action.precondition_version is not None
                    else None
                ),
            },
        )

    def reserve_or_replay_action(
        self,
        *,
        action_id: str,
        plan_id: str,
        incident_id: str,
        action: RemediationAction,
        requires_approval: bool,
    ) -> ActionReservationResult:
        """Reserve idempotency_key atomically, or replay/reject conflicting reuse."""
        digest = compute_args_digest(action.action, action.target, action.args)
        idem_key = action.idempotency_key or f"{incident_id}:{action_id}:{digest[:16]}"

        with self._db.transaction() as conn:
            existing = conn.execute(
                text(
                    """
                    SELECT id, incident_id, action, target, args_digest,
                           execution_state, outcome_payload, external_op_ref
                    FROM remediation_actions
                    WHERE idempotency_key = :idempotency_key
                    FOR UPDATE
                    """
                ),
                {"idempotency_key": idem_key},
            ).first()

            if existing is not None:
                m = existing._mapping
                if (
                    str(m["incident_id"]) != incident_id
                    or str(m["action"]) != action.action
                    or str(m["target"]) != action.target
                    or str(m["args_digest"]) != digest
                ):
                    raise ConflictError(
                        "Idempotency key reuse with conflicting parameters.",
                        f"idempotency_key '{idem_key}' is bound to different action arguments.",
                    )
                state = str(m["execution_state"])
                payload = dict(m["outcome_payload"]) if m["outcome_payload"] is not None else None
                return ActionReservationResult(
                    action_id=str(m["id"]),
                    replayed=(state == "EXECUTED" and payload is not None),
                    execution_state=state,
                    args_digest=digest,
                    outcome_payload=payload,
                    external_op_ref=(
                        str(m["external_op_ref"]) if m["external_op_ref"] is not None else None
                    ),
                )

            try:
                self._insert_action_in_tx(
                    conn,
                    plan_id=plan_id,
                    incident_id=incident_id,
                    action=RemediationAction(
                        action_id=action_id,
                        ladder_level=action.ladder_level,
                        action=action.action,
                        target=action.target,
                        args=action.args,
                        idempotency_class=IdempotencyClass(action.idempotency_class.value),
                        reversibility=Reversibility(action.reversibility.value),
                        blast_radius_services=action.blast_radius_services,
                        precondition_version=action.precondition_version,
                        idempotency_key=idem_key,
                    ),
                    requires_approval=requires_approval,
                )
            except IntegrityError as exc:
                raise ConflictError(
                    "Action idempotency or primary key conflict.",
                    f"Action '{action_id}' or key '{idem_key}' conflicted.",
                ) from exc

            return ActionReservationResult(
                action_id=action_id,
                replayed=False,
                execution_state="PROPOSED",
                args_digest=digest,
            )

    def mark_action_outcome(
        self,
        *,
        action_id: str,
        execution_state: str,
        outcome_payload: dict[str, Any] | None = None,
        external_op_ref: str | None = None,
    ) -> None:
        """Persist action execution outcome for future idempotent HTTP 200 replays."""
        with self._db.transaction() as conn:
            result = conn.execute(
                text(
                    """
                    UPDATE remediation_actions
                    SET execution_state = :execution_state,
                        outcome_payload = COALESCE(
                            CAST(:outcome_payload AS jsonb),
                            outcome_payload
                        ),
                        external_op_ref = COALESCE(:external_op_ref, external_op_ref)
                    WHERE id = :action_id
                    """
                ),
                {
                    "action_id": action_id,
                    "execution_state": execution_state,
                    "outcome_payload": (
                        json.dumps(outcome_payload) if outcome_payload is not None else None
                    ),
                    "external_op_ref": external_op_ref,
                },
            )
            if int(result.rowcount or 0) == 0:
                raise NotFoundError(
                    "Remediation action not found.",
                    f"Unknown action '{action_id}'.",
                )

    def save_approval(
        self,
        approval: ApprovalRecord,
        *,
        expires_at: datetime,
        target_version: str | None = None,
    ) -> None:
        """Persist immutable human approval/edit/reject/escalate record."""
        with self._db.transaction() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO approvals (
                        id, plan_id, action_id, args_digest, target_version,
                        decision, approver_actor, approver_role, rationale,
                        expires_at, decided_at
                    )
                    VALUES (
                        :id, :plan_id, :action_id, :args_digest, :target_version,
                        :decision, :approver_actor, :approver_role, :rationale,
                        :expires_at, :decided_at
                    )
                    """
                ),
                {
                    "id": approval.approval_id,
                    "plan_id": approval.plan_id,
                    "action_id": approval.action_id,
                    "args_digest": approval.args_digest,
                    "target_version": target_version,
                    "decision": approval.decision.value,
                    "approver_actor": approval.actor,
                    "approver_role": approval.role.value,
                    "rationale": approval.rationale,
                    "expires_at": _ensure_utc(expires_at),
                    "decided_at": _ensure_utc(approval.decided_at),
                },
            )

    def get_latest_approval(
        self,
        *,
        plan_id: str,
        action_id: str | None = None,
    ) -> ApprovalRecord | None:
        with self._db.connection() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT id, plan_id, action_id, args_digest, decision,
                           approver_actor, approver_role, rationale, decided_at
                    FROM approvals
                    WHERE plan_id = :plan_id
                      AND (:action_id IS NULL OR action_id = :action_id)
                    ORDER BY decided_at DESC
                    LIMIT 1
                    """
                ),
                {"plan_id": plan_id, "action_id": action_id},
            ).first()
        if row is None:
            return None
        m = row._mapping
        return ApprovalRecord(
            approval_id=str(m["id"]),
            plan_id=str(m["plan_id"]),
            action_id=str(m["action_id"]) if m["action_id"] is not None else None,
            decision=ApprovalDecision(str(m["decision"])),
            args_digest=str(m["args_digest"]),
            actor=str(m["approver_actor"]),
            role=Role(str(m["approver_role"])),
            rationale=str(m["rationale"]),
            decided_at=_ensure_utc(m["decided_at"]),
        )

    def save_verification(self, verification: VerificationRecord) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO verifications (
                        id, incident_id, cause_removed, symptom_resolved,
                        hold_seconds, coverage_pct, before_sli, after_sli,
                        metastable_storm, verified_by, created_at
                    )
                    VALUES (
                        :id, :incident_id, :cause_removed, :symptom_resolved,
                        :hold_seconds, :coverage_pct, :before_sli, :after_sli,
                        :metastable_storm, :verified_by, :created_at
                    )
                    """
                ),
                {
                    "id": verification.verification_id,
                    "incident_id": verification.incident_id,
                    "cause_removed": verification.cause_removed,
                    "symptom_resolved": verification.symptom_resolved,
                    "hold_seconds": verification.hold_seconds,
                    "coverage_pct": verification.coverage_pct,
                    "before_sli": verification.before_sli,
                    "after_sli": verification.after_sli,
                    "metastable_storm": verification.metastable_storm_detected,
                    "verified_by": verification.actor,
                    "created_at": _ensure_utc(verification.verified_at),
                },
            )

    def save_operator_correction(
        self,
        correction: OperatorCorrection,
        *,
        service_id: str,
        failure_mechanism: str,
        previous_claim: dict[str, Any],
        corrected_claim: dict[str, Any],
        policy_version: str = "v1",
    ) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO operator_corrections (
                        id, incident_id, service_id, failure_mechanism,
                        previous_claim, corrected_claim, rationale, actor,
                        policy_version, created_at
                    )
                    VALUES (
                        :id, :incident_id, :service_id, :failure_mechanism,
                        CAST(:previous_claim AS jsonb), CAST(:corrected_claim AS jsonb),
                        :rationale, :actor, :policy_version, :created_at
                    )
                    """
                ),
                {
                    "id": correction.correction_id,
                    "incident_id": correction.incident_id,
                    "service_id": service_id,
                    "failure_mechanism": failure_mechanism,
                    "previous_claim": json.dumps(previous_claim),
                    "corrected_claim": json.dumps(corrected_claim),
                    "rationale": correction.rationale,
                    "actor": correction.actor,
                    "policy_version": policy_version,
                    "created_at": _ensure_utc(correction.recorded_at),
                },
            )

    def list_operator_corrections(
        self,
        *,
        service_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._db.connection() as conn:
            if service_id:
                rows = conn.execute(
                    text(
                        """
                        SELECT id, incident_id, service_id, failure_mechanism,
                               previous_claim, corrected_claim, rationale, actor,
                               policy_version, created_at
                        FROM operator_corrections
                        WHERE service_id = :service_id
                        ORDER BY created_at DESC
                        """
                    ),
                    {"service_id": service_id},
                ).fetchall()
            else:
                rows = conn.execute(
                    text(
                        """
                        SELECT id, incident_id, service_id, failure_mechanism,
                               previous_claim, corrected_claim, rationale, actor,
                               policy_version, created_at
                        FROM operator_corrections
                        ORDER BY created_at DESC
                        """
                    )
                ).fetchall()
        return [
            {
                "id": str(r._mapping["id"]),
                "incident_id": str(r._mapping["incident_id"]),
                "service_id": str(r._mapping["service_id"]),
                "failure_mechanism": str(r._mapping["failure_mechanism"]),
                "previous_claim": dict(r._mapping["previous_claim"]),
                "corrected_claim": dict(r._mapping["corrected_claim"]),
                "rationale": str(r._mapping["rationale"]),
                "actor": str(r._mapping["actor"]),
                "policy_version": str(r._mapping["policy_version"]),
                "created_at": _ensure_utc(r._mapping["created_at"]),
            }
            for r in rows
        ]

    def save_restricted_payload(
        self,
        *,
        payload_id: str,
        entity_type: str,
        entity_id: str,
        field_name: str,
        plaintext: str,
        schema_version: int = 1,
    ) -> EncryptedBlob:
        """Encrypt and persist a restricted payload in restricted_payloads."""
        if self._encryptor is None:
            raise RuntimeError("FieldEncryptor is required to save restricted payloads.")
        blob = self._encryptor.encrypt(
            plaintext,
            entity_type=entity_type,
            entity_id=entity_id,
            field_name=field_name,
            schema_version=schema_version,
        )
        with self._db.transaction() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO restricted_payloads (
                        id, entity_type, entity_id, field_name,
                        schema_version, ciphertext, nonce, key_id
                    )
                    VALUES (
                        :id, :entity_type, :entity_id, :field_name,
                        :schema_version, :ciphertext, :nonce, :key_id
                    )
                    """
                ),
                {
                    "id": payload_id,
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "field_name": field_name,
                    "schema_version": schema_version,
                    "ciphertext": blob.ciphertext,
                    "nonce": blob.nonce,
                    "key_id": blob.key_id,
                },
            )
        return blob

    def load_restricted_payload(
        self,
        *,
        entity_type: str,
        entity_id: str,
        field_name: str,
        schema_version: int = 1,
    ) -> str:
        """Load and decrypt a restricted payload with full AAD verification."""
        if self._encryptor is None:
            raise RuntimeError("FieldEncryptor is required to decrypt restricted payloads.")
        with self._db.connection() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT ciphertext, nonce, key_id
                    FROM restricted_payloads
                    WHERE entity_type = :entity_type
                      AND entity_id = :entity_id
                      AND field_name = :field_name
                      AND schema_version = :schema_version
                    """
                ),
                {
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "field_name": field_name,
                    "schema_version": schema_version,
                },
            ).first()
        if row is None:
            raise NotFoundError(
                "Restricted payload not found.",
                f"No restricted payload for {entity_type}/{entity_id}/{field_name}.",
            )
        blob = EncryptedBlob(
            ciphertext=bytes(row._mapping["ciphertext"]),
            nonce=bytes(row._mapping["nonce"]),
            key_id=str(row._mapping["key_id"]),
        )
        return self._encryptor.decrypt_text(
            blob,
            entity_type=entity_type,
            entity_id=entity_id,
            field_name=field_name,
            schema_version=schema_version,
        )

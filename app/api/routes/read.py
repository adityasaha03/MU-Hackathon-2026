"""Mandated read, SLO update, incident PATCH, history, and incremental event routes (B06)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.adapters.storage.audit_store import PersistedDomainEvent, PostgresAuditStore
from app.adapters.storage.postgres import PostgresDatabase
from app.adapters.storage.repositories import (
    IncidentRepository,
    ServiceRepository,
    SloRepository,
)
from app.api.auth import Principal, require_permission
from app.api.validation import parse_json_body
from app.core.domain.enums import (
    BudgetingStrategy,
    HistoryEventType,
    IncidentStatus,
    Role,
    Severity,
)
from app.core.domain.errors import InvalidInputError, NotFoundError
from app.core.domain.models import RequestObservation as DomainRequestObservation
from app.core.domain.slo_models import ExclusionRule, SLOConfig, SLOResult
from app.core.domain.state_machine import IncidentStateMachine, TransitionContext
from app.core.events.types import DomainEvent
from app.core.stages.observe import evaluate_from_requests

router = APIRouter(tags=["operational"])


class ExclusionUpdateItem(BaseModel):
    """Single exclusion toggle in PUT /slo/{service}."""

    id: str
    enabled: bool


class UpdateSloPayload(BaseModel):
    """Validated body for PUT /slo/{service}."""

    objective: Decimal | None = None
    window_days: int | None = None
    exclusions: list[ExclusionUpdateItem] | None = None
    latency_target_ms: int | None = None
    low_traffic_min_requests: int | None = None
    strategy: BudgetingStrategy | None = None
    expected_version: int | None = None


class PatchIncidentPayload(BaseModel):
    """Validated body for PATCH /incidents/{id}."""

    severity: Severity | None = None
    severity_reason: str | None = None
    status: IncidentStatus | None = None
    reason: str = Field(min_length=1)
    actor: str | None = None
    expected_version: int | None = None


def _get_db(request: Request) -> PostgresDatabase:
    db: PostgresDatabase | None = getattr(request.app.state, "db", None)
    if db is None:
        raise RuntimeError("Database connection pool is not attached to app.state.db.")
    return db


def _iso(dt: datetime | str) -> str:
    if isinstance(dt, str):
        return dt
    normalized = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return normalized.isoformat()


def _load_stored_requests(
    db: PostgresDatabase,
    *,
    service: str | None = None,
    run_id: str | None = None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    limit: int = 500,
) -> list[DomainRequestObservation]:
    clauses: list[str] = []
    params: dict[str, Any] = {"limit": limit}
    if service:
        clauses.append("service = :service")
        params["service"] = service
    if run_id:
        clauses.append("run_id = :run_id")
        params["run_id"] = run_id
    if window_start is not None:
        clauses.append("timestamp >= :window_start")
        params["window_start"] = window_start
    if window_end is not None:
        clauses.append("timestamp <= :window_end")
        params["window_end"] = window_end

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with db.connection() as conn:
        rows = conn.execute(
            text(
                f"""
                SELECT id, run_id, raw_req_id, timestamp, route, service,
                       outcome, attempt_number, is_canary, mesh_rejected,
                       latency_ms, merchant_id
                FROM request_observations
                {where_sql}
                ORDER BY timestamp ASC
                LIMIT :limit
                """
            ),
            params,
        ).fetchall()

    observations: list[DomainRequestObservation] = []
    for row in rows:
        m = row._mapping
        ts = m["timestamp"]
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        outcome = str(m["outcome"])
        attempt_num = int(m["attempt_number"])
        observations.append(
            DomainRequestObservation(
                observation_id=str(m["id"]),
                run_id=str(m["run_id"]),
                request_id=str(m["raw_req_id"]),
                timestamp=ts.astimezone(UTC),
                route=str(m["route"]),
                service=str(m["service"]),
                status_code=503 if outcome == "error" else 200,
                outcome=outcome,
                attempt_number=attempt_num,
                is_canary=bool(m["is_canary"]),
                mesh_rejected=bool(m["mesh_rejected"]),
                is_retry_attempt=attempt_num > 1,
                latency_ms=float(m["latency_ms"]),
                merchant_id=str(m["merchant_id"]) if m["merchant_id"] is not None else None,
            )
        )
    return observations


def _serialize_slo_result(result: SLOResult) -> dict[str, Any]:
    return {
        "numerator_success": result.numerator_success,
        "denominator_eligible": result.denominator_eligible,
        "raw_total": result.raw_total,
        "sli_value": str(result.sli_value),
        "error_budget_remaining": str(result.error_budget_remaining),
        "error_budget_consumed": str(result.error_budget_consumed),
        "excluded_counts": dict(result.excluded_counts),
        "counterfactual_sli": {k: str(v) for k, v in result.counterfactual_sli.items()},
        "tier_evaluations": [
            {
                "tier": t.tier,
                "name": t.name,
                "long_burn_rate": str(t.long_burn_rate),
                "short_burn_rate": str(t.short_burn_rate),
                "threshold": str(t.threshold),
                "firing": t.firing,
            }
            for t in result.tier_evaluations
        ],
        "coverage": str(result.coverage),
        "low_traffic_triggered": result.low_traffic_triggered,
    }


def _evaluate_slo_dto(
    cfg: SLOConfig,
    svc_requests: list[DomainRequestObservation],
    *,
    on_edge_path: bool,
) -> dict[str, Any]:
    eval_now = (
        max((r.timestamp for r in svc_requests), default=datetime.now(UTC))
        if svc_requests
        else datetime.now(UTC)
    )
    rolling_reqs = max(len(svc_requests), cfg.window_days * 8_640_000)
    stage_out = evaluate_from_requests(
        svc_requests,
        cfg,
        on_edge_path=on_edge_path,
        now=eval_now,
        rolling_window_requests=rolling_reqs,
    )
    current_eval = (
        _serialize_slo_result(stage_out.slo_result)
        if stage_out.slo_result is not None
        else None
    )
    return {
        "id": cfg.id,
        "service": cfg.service,
        "objective": str(cfg.objective),
        "window_days": cfg.window_days,
        "exclusions": [
            {
                "id": ex.id,
                "description": ex.description,
                "field": ex.field,
                "operator": ex.operator,
                "value": ex.value,
                "enabled": ex.enabled,
            }
            for ex in cfg.exclusions
        ],
        "page_burn_rate": (
            str(cfg.burn_tiers[0].burn_rate_threshold) if cfg.burn_tiers else "14.4"
        ),
        "page_windows": [float(t.burn_rate_threshold) for t in cfg.burn_tiers],
        "latency_target_ms": cfg.latency_target_ms,
        "low_traffic_min_requests": cfg.low_traffic_min_requests,
        "strategy": cfg.budgeting_strategy.value,
        "config_version": cfg.version,
        "current_evaluation": current_eval,
    }


def _serialize_incident_summary(row_map: Any) -> dict[str, Any]:
    return {
        "id": str(row_map["id"]),
        "service": str(row_map["service_id"]),
        "summary": str(row_map["summary"]),
        "severity": str(row_map["severity"]),
        "severity_reason": str(row_map["severity_reason"]),
        "status": str(row_map["status"]),
        "decision_state": str(row_map["decision_state"]),
        "attributed_cause": row_map["attributed_cause"],
        "blast_radius": row_map["blast_radius"] or None,
        "error_budget_consumed": str(row_map["error_budget_consumed"]),
        "error_budget_remaining": str(row_map["error_budget_remaining"]),
        "version": int(row_map["version"]),
        "created_at": _iso(row_map["created_at"]),
        "updated_at": _iso(row_map["updated_at"]),
    }


def _serialize_history_event(item: PersistedDomainEvent) -> dict[str, Any]:
    ev = item.event
    return {
        "audit_seq": item.audit_seq,
        "id": ev.event_id,
        "entity_id": ev.entity_id,
        "event_type": ev.event_type.value,
        "stage": ev.stage,
        "actor": ev.actor,
        "role": ev.role.value,
        "timestamp": _iso(ev.timestamp),
        "note": ev.note,
        "before_value": ev.before_value,
        "after_value": ev.after_value,
        "evidence_ids": list(ev.evidence_ids),
    }


@router.get("/services")
async def list_services(
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
    run_scope: Annotated[str, Query()] = "default",
) -> list[dict[str, Any]]:
    """Return seeded service catalog with dependency edges and control-plane objects."""
    db = _get_db(request)
    repo = ServiceRepository(db)
    services = repo.list_services(run_scope=run_scope)
    return [
        {
            "id": svc.id,
            "name": svc.name,
            "owning_team": svc.owning_team,
            "on_edge_path": svc.on_edge_path,
            "dependencies": list(svc.dependencies),
            "control_plane_objects": list(svc.control_plane_objects),
        }
        for svc in services
    ]


@router.get("/slo")
async def list_slos(
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
) -> list[dict[str, Any]]:
    """Return all SLO configs paired with live SLI/SLO evaluation from stored observations."""
    db = _get_db(request)
    slo_repo = SloRepository(db)
    svc_repo = ServiceRepository(db)
    services_by_id = {s.id: s for s in svc_repo.list_services()}
    all_requests = _load_stored_requests(db, limit=2000)

    by_service: dict[str, list[DomainRequestObservation]] = {}
    for obs in all_requests:
        by_service.setdefault(obs.service, []).append(obs)

    result: list[dict[str, Any]] = []
    for cfg in slo_repo.list_all():
        svc_node = services_by_id.get(cfg.service)
        on_edge = svc_node.on_edge_path if svc_node is not None else True
        result.append(
            _evaluate_slo_dto(
                cfg,
                by_service.get(cfg.service, []),
                on_edge_path=on_edge,
            )
        )
    return result


@router.put("/slo/{service}")
async def update_slo(
    service: str,
    request: Request,
    principal: Annotated[Principal, Depends(require_permission("slo:write"))],
) -> dict[str, Any]:
    """Update service SLO in DB and immediately recompute from stored telemetry."""
    payload = await parse_json_body(request, UpdateSloPayload)

    if (
        payload.objective is None
        and payload.window_days is None
        and payload.exclusions is None
        and payload.latency_target_ms is None
        and payload.low_traffic_min_requests is None
        and payload.strategy is None
    ):
        raise InvalidInputError(
            "Empty SLO update payload.",
            "Provide at least one SLO field to update (objective, window_days, exclusions, etc.).",
        )

    if payload.objective is not None and not (Decimal("0") < payload.objective < Decimal("1")):
        raise InvalidInputError(
            "Invalid field 'objective'.",
            "Field 'objective' must be strictly between 0 and 1 (e.g. 0.999 or 0.99).",
        )
    if payload.window_days is not None and payload.window_days <= 0:
        raise InvalidInputError(
            "Invalid field 'window_days'.",
            "Field 'window_days' must be greater than 0.",
        )
    if payload.latency_target_ms is not None and payload.latency_target_ms <= 0:
        raise InvalidInputError(
            "Invalid field 'latency_target_ms'.",
            "Field 'latency_target_ms' must be greater than 0.",
        )
    if payload.low_traffic_min_requests is not None and payload.low_traffic_min_requests < 0:
        raise InvalidInputError(
            "Invalid field 'low_traffic_min_requests'.",
            "Field 'low_traffic_min_requests' must be non-negative.",
        )

    db = _get_db(request)
    slo_repo = SloRepository(db)
    svc_repo = ServiceRepository(db)
    current = slo_repo.get_by_service(service)
    if current is None:
        raise NotFoundError(
            "SLO config not found.",
            f"Unknown service or missing SLO config for '{service}'.",
        )

    updated_exclusions = current.exclusions
    if payload.exclusions is not None:
        toggle_map = {item.id: item.enabled for item in payload.exclusions}
        updated_exclusions = tuple(
            ExclusionRule(
                id=ex.id,
                description=ex.description,
                field=ex.field,
                operator=ex.operator,
                value=ex.value,
                enabled=toggle_map.get(ex.id, ex.enabled),
            )
            for ex in current.exclusions
        )

    expected_version = (
        payload.expected_version if payload.expected_version is not None else current.version
    )
    candidate = SLOConfig(
        id=current.id,
        service=current.service,
        objective=payload.objective if payload.objective is not None else current.objective,
        window_days=payload.window_days if payload.window_days is not None else current.window_days,
        budgeting_strategy=(
            payload.strategy if payload.strategy is not None else current.budgeting_strategy
        ),
        burn_tiers=current.burn_tiers,
        exclusions=updated_exclusions,
        latency_target_ms=(
            payload.latency_target_ms
            if payload.latency_target_ms is not None
            else current.latency_target_ms
        ),
        low_traffic_min_requests=(
            payload.low_traffic_min_requests
            if payload.low_traffic_min_requests is not None
            else current.low_traffic_min_requests
        ),
        version=expected_version,
    )
    persisted = slo_repo.update_slo(
        candidate,
        expected_version=expected_version,
        changed_by=principal.actor_id,
    )

    svc_requests = _load_stored_requests(db, service=service, limit=2000)
    services_by_id = {s.id: s for s in svc_repo.list_services()}
    on_edge = services_by_id[service].on_edge_path if service in services_by_id else True
    return _evaluate_slo_dto(persisted, svc_requests, on_edge_path=on_edge)


@router.get("/observations")
async def list_observations(
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
    service: Annotated[str | None, Query()] = None,
    run_id: Annotated[str | None, Query()] = None,
    window_start: Annotated[datetime | None, Query()] = None,
    window_end: Annotated[datetime | None, Query()] = None,
    kind: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    """Return bounded telemetry observations, query records, and explicit gaps."""
    if kind is not None and kind not in {"request", "metric", "log", "span"}:
        raise InvalidInputError(
            f"Invalid observation kind '{kind}'.",
            "Query parameter 'kind' must be one of: request, metric, log, span.",
        )

    db = _get_db(request)
    requests_out: list[dict[str, Any]] = []
    metrics_out: list[dict[str, Any]] = []
    logs_out: list[dict[str, Any]] = []
    spans_out: list[dict[str, Any]] = []
    query_records_out: list[dict[str, Any]] = []
    gaps_out: list[dict[str, Any]] = []

    with db.connection() as conn:
        if kind in (None, "request"):
            clauses: list[str] = []
            params: dict[str, Any] = {"limit": limit}
            if service:
                clauses.append("service = :service")
                params["service"] = service
            if run_id:
                clauses.append("run_id = :run_id")
                params["run_id"] = run_id
            if window_start:
                clauses.append("timestamp >= :ws")
                params["ws"] = window_start
            if window_end:
                clauses.append("timestamp <= :we")
                params["we"] = window_end
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = conn.execute(
                text(
                    f"""
                    SELECT id, run_id, raw_req_id, timestamp, route, service,
                           is_known_service, outcome, attempt_number, is_canary,
                           mesh_rejected, latency_ms, merchant_id
                    FROM request_observations
                    {where_sql}
                    ORDER BY timestamp DESC
                    LIMIT :limit
                    """
                ),
                params,
            ).fetchall()
            for r in rows:
                m = r._mapping
                requests_out.append(
                    {
                        "id": str(m["id"]),
                        "run_id": str(m["run_id"]),
                        "raw_req_id": str(m["raw_req_id"]),
                        "timestamp": _iso(m["timestamp"]),
                        "route": str(m["route"]),
                        "service": str(m["service"]),
                        "is_known_service": bool(m["is_known_service"]),
                        "outcome": str(m["outcome"]),
                        "attempt_number": int(m["attempt_number"]),
                        "is_canary": bool(m["is_canary"]),
                        "mesh_rejected": bool(m["mesh_rejected"]),
                        "latency_ms": int(m["latency_ms"]),
                        "merchant_id": m["merchant_id"],
                    }
                )

        if kind in (None, "metric"):
            m_clauses: list[str] = []
            m_params: dict[str, Any] = {"limit": limit}
            if service:
                m_clauses.append("labels->>'service' = :service")
                m_params["service"] = service
            if run_id:
                m_clauses.append("run_id = :run_id")
                m_params["run_id"] = run_id
            m_where = ("WHERE " + " AND ".join(m_clauses)) if m_clauses else ""
            rows = conn.execute(
                text(
                    f"""
                    SELECT id, run_id, name, labels, window_start, window_end,
                           value, source_adapter
                    FROM metric_series
                    {m_where}
                    ORDER BY window_start DESC
                    LIMIT :limit
                    """
                ),
                m_params,
            ).fetchall()
            for r in rows:
                m = r._mapping
                metrics_out.append(
                    {
                        "id": str(m["id"]),
                        "run_id": str(m["run_id"]),
                        "name": str(m["name"]),
                        "labels": dict(m["labels"]),
                        "window_start": _iso(m["window_start"]),
                        "window_end": _iso(m["window_end"]),
                        "value": str(m["value"]),
                        "source_adapter": str(m["source_adapter"]),
                    }
                )

        if kind in (None, "log"):
            l_clauses: list[str] = []
            l_params: dict[str, Any] = {"limit": limit}
            if service:
                l_clauses.append("service = :service")
                l_params["service"] = service
            if run_id:
                l_clauses.append("run_id = :run_id")
                l_params["run_id"] = run_id
            l_where = ("WHERE " + " AND ".join(l_clauses)) if l_clauses else ""
            rows = conn.execute(
                text(
                    f"""
                    SELECT id, run_id, timestamp, service, level, message,
                           trace_id, request_id, injection_flagged
                    FROM log_lines
                    {l_where}
                    ORDER BY timestamp DESC
                    LIMIT :limit
                    """
                ),
                l_params,
            ).fetchall()
            for r in rows:
                m = r._mapping
                logs_out.append(
                    {
                        "id": str(m["id"]),
                        "run_id": str(m["run_id"]),
                        "timestamp": _iso(m["timestamp"]),
                        "service": str(m["service"]),
                        "level": str(m["level"]),
                        "message": str(m["message"]),
                        "trace_id": m["trace_id"],
                        "request_id": m["request_id"],
                        "injection_flagged": bool(m["injection_flagged"]),
                    }
                )

        if kind in (None, "span"):
            s_clauses: list[str] = []
            s_params: dict[str, Any] = {"limit": limit}
            if service:
                s_clauses.append("service = :service")
                s_params["service"] = service
            if run_id:
                s_clauses.append("run_id = :run_id")
                s_params["run_id"] = run_id
            s_where = ("WHERE " + " AND ".join(s_clauses)) if s_clauses else ""
            rows = conn.execute(
                text(
                    f"""
                    SELECT id, run_id, trace_id, span_id, parent_span_id, service,
                           span_kind, status_code, response_flags, attributes
                    FROM trace_spans
                    {s_where}
                    LIMIT :limit
                    """
                ),
                s_params,
            ).fetchall()
            for r in rows:
                m = r._mapping
                spans_out.append(
                    {
                        "id": str(m["id"]),
                        "run_id": str(m["run_id"]),
                        "trace_id": str(m["trace_id"]),
                        "span_id": str(m["span_id"]),
                        "parent_span_id": m["parent_span_id"],
                        "service": str(m["service"]),
                        "span_kind": str(m["span_kind"]),
                        "status_code": int(m["status_code"]),
                        "response_flags": m["response_flags"],
                        "attributes": dict(m["attributes"]),
                    }
                )

        q_rows = conn.execute(
            text(
                """
                SELECT id, incident_id, backend, query_text, scope,
                       result_count, result_ids, gap_reason, executed_at
                FROM query_records
                ORDER BY executed_at DESC
                LIMIT :limit
                """
            ),
            {"limit": limit},
        ).fetchall()
        for r in q_rows:
            m = r._mapping
            scope = dict(m["scope"])
            query_records_out.append(
                {
                    "id": str(m["id"]),
                    "incident_id": m["incident_id"],
                    "backend": str(m["backend"]),
                    "query_text": str(m["query_text"]),
                    "interval_start": str(scope.get("window_start", "")),
                    "interval_end": str(scope.get("window_end", "")),
                    "clickable_url": str(scope.get("clickable_url", "")),
                    "result_ids": list(m["result_ids"]),
                    "error": m["gap_reason"],
                    "duration_ms": int(scope.get("duration_ms", 0)),
                }
            )
            if m["gap_reason"]:
                gaps_out.append(
                    {
                        "gap_type": "telemetry_join_gap",
                        "backend": str(m["backend"]),
                        "description": str(m["gap_reason"]),
                        "degraded": True,
                        "recoverable": True,
                    }
                )

    return {
        "requests": requests_out,
        "metrics": metrics_out,
        "logs": logs_out,
        "spans": spans_out,
        "query_records": query_records_out,
        "gaps": gaps_out,
    }


@router.get("/incidents")
async def list_incidents(
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
    severity: Annotated[Severity | None, Query()] = None,
    status_filter: Annotated[IncidentStatus | None, Query(alias="status")] = None,
    service: Annotated[str | None, Query()] = None,
) -> list[dict[str, Any]]:
    """List incidents with optional severity, status, and service filters."""
    db = _get_db(request)
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if severity is not None:
        clauses.append("severity = :severity")
        params["severity"] = severity.value
    if status_filter is not None:
        clauses.append("status = :status")
        params["status"] = status_filter.value
    if service:
        clauses.append("service_id = :service")
        params["service"] = service
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    with db.connection() as conn:
        rows = conn.execute(
            text(
                f"""
                SELECT id, service_id, summary, severity, severity_reason, status,
                       decision_state, attributed_cause, blast_radius,
                       error_budget_consumed, error_budget_remaining,
                       version, created_at, updated_at
                FROM incidents
                {where_sql}
                ORDER BY created_at DESC
                """
            ),
            params,
        ).fetchall()
    return [_serialize_incident_summary(r._mapping) for r in rows]


@router.get("/incidents/{incident_id}")
async def get_incident_detail(
    incident_id: str,
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
) -> dict[str, Any]:
    """Return full incident detail view, or 404 NOT_FOUND for unknown IDs."""
    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    slo_repo = SloRepository(db)

    with db.connection() as conn:
        inc_row = conn.execute(
            text(
                """
                SELECT id, service_id, summary, severity, severity_reason, status,
                       decision_state, attributed_cause, blast_radius,
                       error_budget_consumed, error_budget_remaining,
                       version, created_at, updated_at
                FROM incidents
                WHERE id = :id
                """
            ),
            {"id": incident_id},
        ).first()
        if inc_row is None:
            raise NotFoundError(
                "Incident not found.",
                f"Unknown incident '{incident_id}'; never substituting another ID.",
            )

        summary = _serialize_incident_summary(inc_row._mapping)
        service_id = str(inc_row._mapping["service_id"])

        attr_row = conn.execute(
            text(
                """
                SELECT object_kind, object_name, field, previous_value, current_value,
                       change_event, actor, ruled_out, evidence_ids, missing_evidence,
                       operator_question
                FROM attributions
                WHERE incident_id = :id
                ORDER BY created_at DESC
                LIMIT 1
                """
            ),
            {"id": incident_id},
        ).first()

        obs_rows = conn.execute(
            text(
                """
                SELECT observation_kind, observation_id, linked_at
                FROM incident_observations
                WHERE incident_id = :id
                ORDER BY linked_at ASC
                """
            ),
            {"id": incident_id},
        ).fetchall()

        q_rows = conn.execute(
            text(
                """
                SELECT id, backend, query_text, scope, result_ids, gap_reason
                FROM query_records
                WHERE incident_id = :id
                ORDER BY executed_at ASC
                """
            ),
            {"id": incident_id},
        ).fetchall()

        plan_rows = conn.execute(
            text(
                """
                SELECT id, ladder_level, approval_state, safety_verdict, created_at
                FROM remediation_plans
                WHERE incident_id = :id
                ORDER BY created_at ASC
                """
            ),
            {"id": incident_id},
        ).fetchall()

        action_rows = conn.execute(
            text(
                """
                SELECT id, plan_id, ladder_level, action, target, args, args_digest,
                       idempotency_key, idempotency_class, reversibility,
                       requires_approval, execution_state, outcome_payload, created_at
                FROM remediation_actions
                WHERE incident_id = :id
                ORDER BY created_at ASC
                """
            ),
            {"id": incident_id},
        ).fetchall()

        approval_rows = conn.execute(
            text(
                """
                SELECT a.id, a.plan_id, a.action_id, a.args_digest, a.decision,
                       a.approver_actor, a.approver_role, a.rationale, a.decided_at
                FROM approvals a
                JOIN remediation_plans p ON p.id = a.plan_id
                WHERE p.incident_id = :id
                ORDER BY a.decided_at ASC
                """
            ),
            {"id": incident_id},
        ).fetchall()

        ver_rows = conn.execute(
            text(
                """
                SELECT id, cause_removed, symptom_resolved, hold_seconds,
                       coverage_pct, before_sli, after_sli, metastable_storm,
                       verified_by, created_at
                FROM verifications
                WHERE incident_id = :id
                ORDER BY created_at ASC
                """
            ),
            {"id": incident_id},
        ).fetchall()

        traj_rows = conn.execute(
            text(
                """
                SELECT step_number, input_digest, reasoning_summary, tool_name,
                       tool_args, tool_result, guardrail_decisions, duration_ms,
                       token_count, model_version, created_at
                FROM agent_trajectories
                WHERE incident_id = :id
                ORDER BY step_number ASC
                """
            ),
            {"id": incident_id},
        ).fetchall()

    attribution_out: dict[str, Any] | None = None
    if attr_row is not None:
        am = attr_row._mapping
        attribution_out = {
            "object_kind": am["object_kind"] or "",
            "object_name": am["object_name"] or "",
            "field": am["field"] or "",
            "previous_value": am["previous_value"] or "",
            "current_value": am["current_value"] or "",
            "change_event": am["change_event"] or "",
            "actor": str(am["actor"]),
            "ruled_out": list(am["ruled_out"] or ()),
            "evidence_ids": list(am["evidence_ids"] or ()),
            "missing_evidence": list(am["missing_evidence"] or ()),
            "needs_review": summary["status"] == IncidentStatus.NEEDS_REVIEW.value,
            "operator_question": am["operator_question"],
        }

    actions_by_plan: dict[str, list[dict[str, Any]]] = {}
    for ar in action_rows:
        am = ar._mapping
        actions_by_plan.setdefault(str(am["plan_id"]), []).append(
            {
                "id": str(am["id"]),
                "ladder_level": str(am["ladder_level"]),
                "action": str(am["action"]),
                "target": str(am["target"]),
                "args": dict(am["args"]),
                "args_digest": str(am["args_digest"]),
                "idempotency_key": str(am["idempotency_key"]),
                "idempotency_class": str(am["idempotency_class"]),
                "reversibility": str(am["reversibility"]),
                "requires_approval": bool(am["requires_approval"]),
                "execution_state": str(am["execution_state"]),
                "outcome_payload": am["outcome_payload"],
                "created_at": _iso(am["created_at"]),
            }
        )

    plans_out = [
        {
            "id": str(pr._mapping["id"]),
            "ladder_level": str(pr._mapping["ladder_level"]),
            "approval_state": str(pr._mapping["approval_state"]),
            "safety_verdict": dict(pr._mapping["safety_verdict"]),
            "actions": actions_by_plan.get(str(pr._mapping["id"]), []),
            "created_at": _iso(pr._mapping["created_at"]),
        }
        for pr in plan_rows
    ]

    slo_cfg = slo_repo.get_by_service(service_id)
    indicator_out: dict[str, Any] | None = None
    if slo_cfg is not None:
        svc_reqs = _load_stored_requests(db, service=service_id, limit=2000)
        if svc_reqs:
            indicator_out = _evaluate_slo_dto(slo_cfg, svc_reqs, on_edge_path=True)[
                "current_evaluation"
            ]

    history_out = [_serialize_history_event(ev) for ev in audit_store.get_history(incident_id)]

    return {
        "incident": summary,
        "indicator": indicator_out,
        "attribution": attribution_out,
        "evidence_links": [
            {
                "kind": str(orow._mapping["observation_kind"]),
                "id": str(orow._mapping["observation_id"]),
                "linked_at": _iso(orow._mapping["linked_at"]),
            }
            for orow in obs_rows
        ],
        "query_records": [
            {
                "backend": str(qr._mapping["backend"]),
                "query_text": str(qr._mapping["query_text"]),
                "interval_start": str(dict(qr._mapping["scope"]).get("window_start", "")),
                "interval_end": str(dict(qr._mapping["scope"]).get("window_end", "")),
                "clickable_url": str(dict(qr._mapping["scope"]).get("clickable_url", "")),
                "result_ids": list(qr._mapping["result_ids"]),
                "error": qr._mapping["gap_reason"],
                "duration_ms": int(dict(qr._mapping["scope"]).get("duration_ms", 0)),
            }
            for qr in q_rows
        ],
        "blast_radius": summary["blast_radius"],
        "plans": plans_out,
        "approvals": [
            {
                "id": str(apr._mapping["id"]),
                "plan_id": str(apr._mapping["plan_id"]),
                "action_id": apr._mapping["action_id"],
                "args_digest": str(apr._mapping["args_digest"]),
                "decision": str(apr._mapping["decision"]),
                "actor": str(apr._mapping["approver_actor"]),
                "role": str(apr._mapping["approver_role"]),
                "rationale": str(apr._mapping["rationale"]),
                "decided_at": _iso(apr._mapping["decided_at"]),
            }
            for apr in approval_rows
        ],
        "verifications": [
            {
                "id": str(vr._mapping["id"]),
                "cause_removed": bool(vr._mapping["cause_removed"]),
                "symptom_resolved": bool(vr._mapping["symptom_resolved"]),
                "hold_seconds": int(vr._mapping["hold_seconds"]),
                "coverage_pct": str(vr._mapping["coverage_pct"]),
                "before_sli": str(vr._mapping["before_sli"]),
                "after_sli": str(vr._mapping["after_sli"]),
                "metastable_storm": bool(vr._mapping["metastable_storm"]),
                "verified_by": str(vr._mapping["verified_by"]),
                "created_at": _iso(vr._mapping["created_at"]),
            }
            for vr in ver_rows
        ],
        "trajectory": [
            {
                "step_number": int(tr._mapping["step_number"]),
                "input_digest": str(tr._mapping["input_digest"]),
                "reasoning_summary": str(tr._mapping["reasoning_summary"]),
                "tool_name": str(tr._mapping["tool_name"]),
                "tool_args": dict(tr._mapping["tool_args"]),
                "tool_result": dict(tr._mapping["tool_result"]),
                "guardrail_decisions": dict(tr._mapping["guardrail_decisions"]),
                "duration_ms": int(tr._mapping["duration_ms"]),
                "token_count": int(tr._mapping["token_count"]),
                "model_version": str(tr._mapping["model_version"]),
                "created_at": _iso(tr._mapping["created_at"]),
            }
            for tr in traj_rows
        ],
        "history": history_out,
    }


@router.patch("/incidents/{incident_id}")
async def patch_incident(
    incident_id: str,
    request: Request,
    principal: Annotated[
        Principal,
        Depends(
            require_permission("incident:change_severity", extra_roles=(Role.PLATFORM_ENGINEER,))
        ),
    ],
) -> dict[str, Any]:
    """Update incident severity or perform legal §9 status transition with audit trail."""
    payload = await parse_json_body(request, PatchIncidentPayload)

    if payload.severity is None and payload.status is None:
        raise InvalidInputError(
            "No incident changes requested.",
            "Provide at least one of 'severity' or 'status' alongside 'reason'.",
        )

    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    repo = IncidentRepository(db, audit_store=audit_store)

    current = repo.get_incident(incident_id)
    if current is None:
        raise NotFoundError(
            "Incident not found.",
            f"Unknown incident '{incident_id}'; never substituting another ID.",
        )

    actor_name = payload.actor or principal.actor_id
    next_status = current.status
    event_type = HistoryEventType.SEVERITY_CHANGED

    if payload.status is not None and payload.status != current.status:
        transition_res = IncidentStateMachine.transition(
            current,
            payload.status,
            TransitionContext(actor=actor_name, reason=payload.reason),
        )
        next_status = transition_res.new_status
        event_type = transition_res.event_type

    existing_stream = audit_store.read_stream_sync(incident_id)
    next_stream_seq = (existing_stream[-1].sequence + 1) if existing_stream else 1
    expected_version = (
        payload.expected_version if payload.expected_version is not None else current.version
    )

    event = DomainEvent(
        event_id=f"EVT-{uuid.uuid4().hex[:12].upper()}",
        stream_id=incident_id,
        sequence=next_stream_seq,
        entity_id=incident_id,
        event_type=event_type,
        stage="human",
        actor=actor_name,
        role=principal.role,
        timestamp=datetime.now(UTC),
        note=payload.reason,
        before_value={
            "severity": current.severity.value,
            "status": current.status.value,
        },
        after_value={
            "severity": (payload.severity or current.severity).value,
            "status": next_status.value,
        },
    )

    updated = repo.update_incident_cas(
        incident_id=incident_id,
        expected_version=expected_version,
        status=next_status if payload.status is not None else None,
        severity=payload.severity,
        severity_reason=payload.severity_reason,
        audit_event=event,
    )

    return {
        "incident": {
            "id": updated.id,
            "service": updated.service,
            "summary": updated.summary,
            "severity": updated.severity.value,
            "severity_reason": updated.severity_reason,
            "status": updated.status.value,
            "decision_state": updated.decision_state.value,
            "error_budget_consumed": str(updated.error_budget_consumed),
            "error_budget_remaining": str(updated.error_budget_remaining),
            "version": updated.version,
            "created_at": _iso(updated.created_at),
            "updated_at": _iso(updated.updated_at),
        },
        "event_id": event.event_id,
    }


@router.get("/history/{entity_id}")
async def get_entity_history(
    entity_id: str,
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
) -> list[dict[str, Any]]:
    """Return ordered append-only HistoryEvent[] for entity_id."""
    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    return [_serialize_history_event(ev) for ev in audit_store.get_history(entity_id)]


@router.get("/events")
async def get_events_after(
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    """Return committed domain events strictly after global audit_seq cursor."""
    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    events = audit_store.get_events_after(after_seq=after, limit=limit)
    next_after = events[-1].audit_seq if events else after
    return {
        "events": [_serialize_history_event(ev) for ev in events],
        "next_after": next_after,
    }

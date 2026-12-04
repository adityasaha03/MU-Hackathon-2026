"""Control routes: POST /replay and POST /agent/control (L0-L3, kill switch) (B14)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.adapters.fixtures.loader import load_scenario_bundle
from app.adapters.storage.audit_store import PostgresAuditStore
from app.adapters.storage.postgres import PostgresDatabase
from app.api.auth import Principal, require_permission
from app.api.validation import parse_json_body
from app.bootstrap.container import AppContainer
from app.core.domain.enums import AutonomyLevel, HistoryEventType, Role
from app.core.domain.errors import InvalidInputError, NotFoundError
from app.core.events.types import DomainEvent

router = APIRouter(tags=["control"])

_FIXTURES_DIR = Path("fixtures")


class ReplayRequestPayload(BaseModel):
    """Body for POST /replay."""

    scenario_id: str = Field(min_length=1)
    mode: Literal["fixture", "otel_live"] = "fixture"
    reasoning_adapter: Literal["rules", "gemini", "fault"] | None = None


class AgentControlPayload(BaseModel):
    """Body for POST /agent/control."""

    incident_id: str | None = None
    command: Literal["set_autonomy", "kill_switch", "take_over", "resume"]
    autonomy_level: AutonomyLevel | None = None
    actor: str = Field(min_length=1)
    rationale: str = Field(min_length=1)


def _get_db(request: Request) -> PostgresDatabase:
    db: PostgresDatabase | None = getattr(request.app.state, "db", None)
    if db is None:
        raise RuntimeError("Database connection pool is not attached to app.state.db.")
    return db


def _resolve_fixture_path(scenario_id: str) -> Path | None:
    code = scenario_id.strip()
    candidates = [
        _FIXTURES_DIR / f"scenario-{code}.compact.json",
        _FIXTURES_DIR / "corrected" / f"scenario-{code}.compact.json",
        _FIXTURES_DIR / "advanced" / f"scenario-{code}.json",
        _FIXTURES_DIR / "advanced" / "variants" / f"{code}.json",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


@router.post("/replay", status_code=status.HTTP_201_CREATED)
async def replay_scenario(
    request: Request,
    principal: Annotated[
        Principal,
        Depends(
            require_permission(
                "replay:scenarios",
                extra_roles=(Role.PLATFORM_ENGINEER,),
            )
        ),
    ],
) -> dict[str, Any]:
    """Replay a scenario as an isolated run_id without overwriting prior history."""
    payload = await parse_json_body(request, ReplayRequestPayload)
    code = payload.scenario_id.strip()
    fixture_path = _resolve_fixture_path(code)
    is_special_r = code.upper() == "R"
    if fixture_path is None and not is_special_r:
        raise NotFoundError(
            "Unknown scenario identifier.",
            f"Scenario '{code}' was not found under fixtures/.",
        )

    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    container: AppContainer | None = getattr(request.app.state, "container", None)
    reasoning_mode = payload.reasoning_adapter or (
        container.settings.reasoning_mode if container else "rules"
    )
    run_id = f"RUN-{code}-{uuid.uuid4().hex[:8].upper()}"
    incident_id = f"INC-{uuid.uuid4().hex[:10].upper()}"
    now = datetime.now(UTC)

    bundle = load_scenario_bundle(fixture_path, run_id) if fixture_path is not None else None
    ws = bundle.window_start if bundle else now - timedelta(minutes=5)
    we = bundle.window_end if bundle else now
    digest = bundle.raw_digest if bundle else f"synthetic-{code}"
    primary_svc = (
        bundle.requests[0].service
        if bundle and bundle.requests
        else "payments-api"
    )
    summary = (
        str(bundle.metadata.get("title") or f"Replay scenario {code}")
        if bundle
        else f"Replay scenario {code} (bounded agent fault/budget test)"
    )

    event_id = f"EVT-{uuid.uuid4().hex[:12].upper()}"
    adapter_mode = "live" if payload.mode == "otel_live" else "fixture"
    event = DomainEvent(
        event_id=event_id,
        stream_id=incident_id,
        sequence=1,
        entity_id=incident_id,
        event_type=HistoryEventType.INCIDENT_DETECTED,
        stage="detect",
        actor=principal.actor_id,
        role=principal.role,
        timestamp=now,
        note=f"Replayed scenario {code} ({payload.mode}, reasoning={reasoning_mode})",
        after_value={
            "run_id": run_id,
            "scenario_id": code,
            "mode": payload.mode,
            "reasoning_adapter": reasoning_mode,
        },
    )

    with db.transaction() as conn:
        conn.execute(
            text(
                """
                INSERT INTO fixture_runs (
                    run_id, scenario_code, adapter_mode, window_start, window_end, source_digest
                )
                VALUES (:run_id, :code, :adapter_mode, :ws, :we, :digest)
                """
            ),
            {
                "run_id": run_id,
                "code": code,
                "adapter_mode": adapter_mode,
                "ws": ws,
                "we": we,
                "digest": digest,
            },
        )
        if bundle and bundle.requests:
            req_params = [
                {
                    "id": f"{run_id}:{req.request_id}",
                    "run_id": run_id,
                    "raw_req_id": req.request_id,
                    "ts": req.timestamp,
                    "route": req.route,
                    "service": req.service,
                    "known": req.service not in bundle.unknown_identifiers,
                    "outcome": req.outcome,
                    "attempt": req.attempt_number,
                    "canary": req.is_canary,
                    "mesh_rej": req.mesh_rejected,
                    "lat": int(req.latency_ms),
                    "merch": req.merchant_id,
                }
                for req in bundle.requests[:200]
            ]
            conn.execute(
                text(
                    """
                    INSERT INTO request_observations (
                        id, run_id, raw_req_id, timestamp, route, service,
                        is_known_service, outcome, attempt_number, is_canary,
                        mesh_rejected, latency_ms, merchant_id
                    )
                    VALUES (
                        :id, :run_id, :raw_req_id, :ts, :route, :service,
                        :known, :outcome, :attempt, :canary, :mesh_rej, :lat, :merch
                    )
                    ON CONFLICT (run_id, raw_req_id) DO NOTHING
                    """
                ),
                req_params,
            )

        conn.execute(
            text(
                """
                INSERT INTO incidents (
                    id, source_incident_id, run_id, service_id, summary,
                    severity, severity_reason, status, decision_state,
                    autonomy_level, kill_switch_active, error_budget_consumed,
                    error_budget_remaining, version, created_at, updated_at
                )
                VALUES (
                    :id, :src_id, :run_id, :service, :summary,
                    'SEV-2', :reason, 'DETECTED', 'UNCONFIRMED',
                    'L1', false, :consumed, :remaining, 1, :now, :now
                )
                """
            ),
            {
                "id": incident_id,
                "src_id": f"SCN-{code}",
                "run_id": run_id,
                "service": primary_svc,
                "summary": summary,
                "reason": f"Scenario {code} replay initialized",
                "consumed": Decimal("0"),
                "remaining": Decimal("1"),
                "now": now,
            },
        )
        audit_store.append_in_tx(conn, (event,))

    return {
        "run_id": run_id,
        "scenario_id": code,
        "mode": payload.mode,
        "reasoning_adapter": reasoning_mode,
        "incident_id": incident_id,
        "event_id": event_id,
    }


@router.post("/agent/control")
async def agent_control(
    request: Request,
    principal: Annotated[
        Principal,
        Depends(
            require_permission(
                "agent:kill_switch",
                extra_roles=(Role.PLATFORM_ENGINEER,),
            )
        ),
    ],
) -> dict[str, Any]:
    """Control agent autonomy (L0-L3), global/targeted kill switch, takeover, and resume."""
    payload = await parse_json_body(request, AgentControlPayload)

    if payload.command == "set_autonomy" and payload.autonomy_level is None:
        raise InvalidInputError(
            "Missing 'autonomy_level' for set_autonomy command.",
            "Provide autonomy_level in ['L0', 'L1', 'L2', 'L3'].",
        )

    db = _get_db(request)
    audit_store = PostgresAuditStore(db)
    now = datetime.now(UTC)

    target_level: AutonomyLevel
    kill_active: bool
    event_type: HistoryEventType

    if payload.command == "kill_switch":
        target_level = AutonomyLevel.L0
        kill_active = True
        event_type = HistoryEventType.KILL_SWITCH_ACTIVATED
    elif payload.command == "take_over":
        target_level = AutonomyLevel.L0
        kill_active = True
        event_type = HistoryEventType.AGENT_TAKEOVER
    elif payload.command == "resume":
        target_level = payload.autonomy_level or AutonomyLevel.L1
        kill_active = target_level == AutonomyLevel.L0
        event_type = HistoryEventType.AGENT_RESUMED
    else:
        assert payload.autonomy_level is not None
        target_level = payload.autonomy_level
        kill_active = target_level == AutonomyLevel.L0
        event_type = (
            HistoryEventType.KILL_SWITCH_ACTIVATED
            if kill_active
            else HistoryEventType.STAGE_TRANSITIONED
        )

    affected_ids: list[str] = []
    event_ids: list[str] = []

    with db.transaction() as conn:
        if payload.incident_id is not None:
            inc_row = conn.execute(
                text("SELECT id, autonomy_level FROM incidents WHERE id = :id"),
                {"id": payload.incident_id},
            ).first()
            if inc_row is None:
                raise NotFoundError(
                    "Incident not found.",
                    f"Unknown incident '{payload.incident_id}'.",
                )
            rows = [inc_row]
        else:
            rows = list(
                conn.execute(
                    text(
                        "SELECT id, autonomy_level FROM incidents "
                        "WHERE status <> 'RESOLVED' ORDER BY created_at DESC"
                    )
                ).fetchall()
            )

        if rows:
            target_ids = [str(r._mapping["id"]) for r in rows]
            conn.execute(
                text(
                    """
                    UPDATE incidents
                    SET autonomy_level = :lvl,
                        kill_switch_active = :ks,
                        version = version + 1,
                        updated_at = now()
                    WHERE id = ANY(:ids)
                    """
                ),
                {"lvl": target_level.value, "ks": kill_active, "ids": target_ids},
            )
            events_to_append: list[DomainEvent] = []
            for r in rows:
                iid = str(r._mapping["id"])
                prev_lvl = str(r._mapping["autonomy_level"])
                affected_ids.append(iid)
                seq_row = conn.execute(
                    text(
                        "SELECT COALESCE(MAX(stream_seq), 0) "
                        "FROM domain_events WHERE stream_id = :sid"
                    ),
                    {"sid": iid},
                ).first()
                next_seq = (int(seq_row[0]) if seq_row is not None else 0) + 1
                eid = f"EVT-{uuid.uuid4().hex[:12].upper()}"
                event_ids.append(eid)
                events_to_append.append(
                    DomainEvent(
                        event_id=eid,
                        stream_id=iid,
                        sequence=next_seq,
                        entity_id=iid,
                        event_type=event_type,
                        stage="human",
                        actor=payload.actor,
                        role=principal.role,
                        timestamp=now,
                        note=f"Agent control {payload.command} -> {target_level.value}: "
                        f"{payload.rationale}",
                        before_value={"autonomy_level": prev_lvl},
                        after_value={
                            "autonomy_level": target_level.value,
                            "kill_switch_active": kill_active,
                        },
                    )
                )
            audit_store.append_in_tx(conn, events_to_append)

    primary_event_id = event_ids[0] if event_ids else f"EVT-{uuid.uuid4().hex[:12].upper()}"
    return {
        "command": payload.command,
        "autonomy_level": target_level.value,
        "kill_switch_active": kill_active,
        "affected_incidents": affected_ids,
        "event_id": primary_event_id,
    }

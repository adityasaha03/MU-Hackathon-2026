"""Integration tests for R13 self-observability, /metrics, /alerts, and 3 alerts (B12)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from app.adapters.storage.postgres import PostgresDatabase
from app.adapters.telemetry.self_observability import SelfObservabilityRegistry
from app.api.main import create_app
from app.core.domain.enums import Role
from fastapi.testclient import TestClient
from sqlalchemy import text


@pytest.fixture(scope="module")
def db() -> Iterator[PostgresDatabase]:
    database = PostgresDatabase(prefer_pooled=False)
    yield database
    database.dispose()


def _cleanup_self_alerts(db: PostgresDatabase) -> None:
    with db.transaction() as conn:
        conn.execute(
            text(
                "DELETE FROM self_alerts "
                "WHERE id IN ('ALT-BURN-THRESHOLD', 'ALT-WORKER-STALL', 'ALT-SELF-HEAL-CONFLICT')"
            )
        )


def test_stage_tool_llm_spans_and_prometheus_metrics(db: PostgresDatabase) -> None:
    app = create_app(db=db)
    reg: SelfObservabilityRegistry = app.state.observability

    with reg.trace_stage("observe", incident_id="INC-OBS-1"):
        with reg.trace_call("tool", "prometheus_query", incident_id="INC-OBS-1"):
            pass
        with reg.trace_call("llm", "gemini_attribute", incident_id="INC-OBS-1"):
            reg.record_llm_call(adapter="gemini", succeeded=True, duration_ms=12.5, tokens=320)

    assert len(reg.spans) == 3
    assert {s.kind for s in reg.spans} == {"stage", "tool", "llm"}
    assert all(s.incident_id == "INC-OBS-1" and len(s.trace_id) == 32 for s in reg.spans)

    with TestClient(app) as client:
        res = client.get("/metrics")
        assert res.status_code == 200
        body = res.text
        assert "chabagan_api_requests_total" in body
        assert "chabagan_worker_queue_age_seconds" in body
        assert "chabagan_stage_duration_ms_sum" in body
        assert "chabagan_llm_calls_total 1" in body
        assert "chabagan_platform_slo_availability" in body


def test_three_mandatory_alerts_transition_cleared_firing_cleared_and_degraded_flags(
    db: PostgresDatabase,
) -> None:
    try:
        reg = SelfObservabilityRegistry(db=db)
        t0 = datetime.now(UTC)

        # Initial evaluation -> all 3 CLEARED
        initial = {a.name: a for a in reg.evaluate_alerts(now=t0)}
        assert initial["burn_threshold"].state == "CLEARED"
        assert initial["worker_stall_queue_age"].state == "CLEARED"
        assert initial["self_heal_conflict"].state == "CLEARED"

        # Trigger all 3 alerts -> all 3 FIRING with evidence
        t1 = t0 + timedelta(seconds=10)
        firing = {
            a.name: a
            for a in reg.evaluate_alerts(
                burn_rate=18.2,
                queue_age_seconds=95,
                self_heal_conflicts=2,
                evidence={
                    "burn_threshold": ["MET-BURN-18.2"],
                    "worker_stall_queue_age": ["JOB-STALL-95S"],
                    "self_heal_conflict": ["ACT-ARGOCD-01"],
                },
                now=t1,
            )
        }
        for name in ("burn_threshold", "worker_stall_queue_age", "self_heal_conflict"):
            assert firing[name].state == "FIRING"
            assert firing[name].cleared_at is None
            assert firing[name].fired_at == t1
            assert len(firing[name].evidence) == 1

        # Resolve all 3 conditions -> transition FIRING -> CLEARED
        t2 = t1 + timedelta(seconds=30)
        cleared = {
            a.name: a
            for a in reg.evaluate_alerts(
                burn_rate=0.8,
                queue_age_seconds=0,
                self_heal_conflicts=0,
                now=t2,
            )
        }
        for name in ("burn_threshold", "worker_stall_queue_age", "self_heal_conflict"):
            assert cleared[name].state == "CLEARED"
            assert cleared[name].cleared_at == t2

        # Dead-man's switch expires when worker heartbeat is stale (> 60s)
        reg.record_heartbeat("worker", now=t0)
        dms_stale = reg.check_dead_mans_switch(max_age_seconds=60, now=t0 + timedelta(seconds=90))
        assert dms_stale["ok"] is False
        reg.record_heartbeat("api", now=t0 + timedelta(seconds=85))
        reg.record_heartbeat("worker", now=t0 + timedelta(seconds=85))
        dms_fresh = reg.check_dead_mans_switch(max_age_seconds=60, now=t0 + timedelta(seconds=90))
        assert dms_fresh["ok"] is True

        # Degraded flags exposed on GET /alerts
        app = create_app(db=db)
        app_reg: SelfObservabilityRegistry = app.state.observability
        app_reg.set_degraded("prometheus", "Telemetry backend timeout")
        app_reg.set_degraded("gemini", "LLM quota exceeded; rules fallback active")

        with TestClient(app) as client:
            assert client.get("/alerts").status_code == 401
            tok = client.post("/auth/switch-role", json={"role": Role.VIEWER.value}).json()[
                "token"
            ]
            alerts_res = client.get("/alerts", headers={"Authorization": f"Bearer {tok}"})
            assert alerts_res.status_code == 200
            data = alerts_res.json()
            assert data["platform_slo_healthy"] is True
            assert len(data["alerts"]) == 3
            assert "prometheus" in data["degraded_modes"]
            assert "gemini" in data["degraded_modes"]
            assert len(data["degraded_flags"]) == 2
    finally:
        _cleanup_self_alerts(db)

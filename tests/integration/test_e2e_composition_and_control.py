"""Integration tests for B14 composition root, config-only adapter swap, /replay, /agent/control."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest
from app.adapters.fixtures.adapters import (
    FixtureLogQuery,
    FixtureMetricsQuery,
    FixtureTraceQuery,
)
from app.adapters.reasoning.fault_adapter import FaultReasoningAdapter
from app.adapters.reasoning.gemini_adapter import GeminiReasoningAdapter
from app.adapters.reasoning.rules_adapter import RulesReasoningAdapter
from app.adapters.remediation.git_saga import GitSagaRemediationAdapter
from app.adapters.storage.postgres import PostgresDatabase
from app.adapters.storage.seed import seed_database
from app.adapters.telemetry.loki_adapter import LokiLogAdapter
from app.adapters.telemetry.prometheus_adapter import PrometheusMetricsAdapter
from app.adapters.telemetry.tempo_adapter import TempoTraceAdapter
from app.api.main import create_app
from app.bootstrap.container import build_container
from app.core.domain.enums import Role
from app.worker.main import SimulatedClusterRemediationPort
from fastapi.testclient import TestClient
from sqlalchemy import text


@pytest.fixture(scope="module")
def db() -> Iterator[PostgresDatabase]:
    database = PostgresDatabase(prefer_pooled=False)
    seed_database(database)
    yield database
    database.dispose()


def _cleanup_runs(db: PostgresDatabase, run_ids: list[str], incident_ids: list[str]) -> None:
    with db.transaction() as conn:
        for iid in incident_ids:
            conn.execute(
                text("DELETE FROM domain_events WHERE entity_id = :iid OR stream_id = :iid"),
                {"iid": iid},
            )
            conn.execute(text("DELETE FROM incidents WHERE id = :iid"), {"iid": iid})
        for rid in run_ids:
            conn.execute(text("DELETE FROM request_observations WHERE run_id = :rid"), {"rid": rid})
            conn.execute(text("DELETE FROM fixture_runs WHERE run_id = :rid"), {"rid": rid})
        conn.execute(
            text(
                "UPDATE audit_sequence_state "
                "SET last_seq = COALESCE((SELECT MAX(audit_seq) FROM domain_events), 0) "
                "WHERE singleton_id = 1"
            )
        )


def test_config_only_10_port_adapter_swap(db: PostgresDatabase) -> None:
    c_rules = build_container(db=db, profile="fixture")
    assert isinstance(c_rules.reasoning, RulesReasoningAdapter)
    assert isinstance(c_rules.metrics_query, FixtureMetricsQuery)
    assert isinstance(c_rules.log_query, FixtureLogQuery)
    assert isinstance(c_rules.trace_query, FixtureTraceQuery)
    assert isinstance(c_rules.remediation, SimulatedClusterRemediationPort)
    assert c_rules.incident_command is not None

    c_fault = build_container(db=db, overrides={"reasoning": {"mode": "fault"}})
    assert isinstance(c_fault.reasoning, FaultReasoningAdapter)
    assert isinstance(c_fault.metrics_query, FixtureMetricsQuery)

    c_live = build_container(db=db, profile="live")
    assert isinstance(c_live.reasoning, GeminiReasoningAdapter)
    assert isinstance(c_live.metrics_query, PrometheusMetricsAdapter)
    assert isinstance(c_live.log_query, LokiLogAdapter)
    assert isinstance(c_live.trace_query, TempoTraceAdapter)
    assert isinstance(c_live.remediation, GitSagaRemediationAdapter)

    cmd_res = asyncio.run(
        c_live.incident_command.handle("ping", {"x": 1}, "sre-demo", Role.SRE)  # type: ignore[union-attr]
    )
    assert cmd_res.status_code == 200
    assert cmd_res.payload["reasoning_mode"] == "gemini"


def test_replay_isolation_agent_control_kill_switch_and_all_routers(
    db: PostgresDatabase,
) -> None:
    created_runs: list[str] = []
    created_incidents: list[str] = []

    try:
        with TestClient(create_app(db=db)) as client:
            viewer_tok = client.post(
                "/auth/switch-role", json={"role": Role.VIEWER.value}
            ).json()["token"]
            sre_tok = client.post(
                "/auth/switch-role", json={"role": Role.SRE.value}
            ).json()["token"]
            viewer_hdr = {"Authorization": f"Bearer {viewer_tok}"}
            sre_hdr = {"Authorization": f"Bearer {sre_tok}"}

            # Learning calibration router mounted cleanly
            cal_res = client.get("/learning/calibration", headers=viewer_hdr)
            assert cal_res.status_code == 200
            assert "sample_size" in cal_res.json()

            # Replay scenario A and scenario B -> both preserved independently
            assert client.post("/replay", json={"scenario_id": "A"}).status_code == 401
            assert (
                client.post(
                    "/replay", headers=viewer_hdr, json={"scenario_id": "A"}
                ).status_code
                == 403
            )
            assert (
                client.post(
                    "/replay", headers=sre_hdr, json={"scenario_id": "UNKNOWN-ZZZ"}
                ).status_code
                == 404
            )

            rep_a = client.post(
                "/replay",
                headers=sre_hdr,
                json={"scenario_id": "A", "mode": "fixture", "reasoning_adapter": "rules"},
            )
            assert rep_a.status_code == 201
            body_a = rep_a.json()
            created_runs.append(body_a["run_id"])
            created_incidents.append(body_a["incident_id"])

            rep_b = client.post(
                "/replay",
                headers=sre_hdr,
                json={"scenario_id": "B", "mode": "fixture", "reasoning_adapter": "fault"},
            )
            assert rep_b.status_code == 201
            body_b = rep_b.json()
            created_runs.append(body_b["run_id"])
            created_incidents.append(body_b["incident_id"])

            assert body_a["run_id"] != body_b["run_id"]
            assert body_a["incident_id"] != body_b["incident_id"]

            # Raise autonomy to L2 on incident A, then hit global kill_switch -> L0
            set_l2 = client.post(
                "/agent/control",
                headers=sre_hdr,
                json={
                    "incident_id": body_a["incident_id"],
                    "command": "set_autonomy",
                    "autonomy_level": "L2",
                    "actor": "sre-demo",
                    "rationale": "Allow L2 during verification",
                },
            )
            assert set_l2.status_code == 200
            assert set_l2.json()["autonomy_level"] == "L2"

            ks_res = client.post(
                "/agent/control",
                headers=sre_hdr,
                json={
                    "command": "kill_switch",
                    "actor": "sre-demo",
                    "rationale": "Emergency halt across active incidents",
                },
            )
            assert ks_res.status_code == 200
            ks_body = ks_res.json()
            assert ks_body["autonomy_level"] == "L0"
            assert ks_body["kill_switch_active"] is True
            assert body_a["incident_id"] in ks_body["affected_incidents"]
            assert body_b["incident_id"] in ks_body["affected_incidents"]

            hist_a = client.get(f"/history/{body_a['incident_id']}", headers=viewer_hdr).json()
            assert hist_a[-1]["event_type"] == "kill_switch_activated"

            resume_res = client.post(
                "/agent/control",
                headers=sre_hdr,
                json={
                    "incident_id": body_a["incident_id"],
                    "command": "resume",
                    "autonomy_level": "L1",
                    "actor": "sre-demo",
                    "rationale": "Resume at L1 after review",
                },
            )
            assert resume_res.status_code == 200
            assert resume_res.json()["autonomy_level"] == "L1"
            assert resume_res.json()["kill_switch_active"] is False
    finally:
        _cleanup_runs(db, created_runs, created_incidents)

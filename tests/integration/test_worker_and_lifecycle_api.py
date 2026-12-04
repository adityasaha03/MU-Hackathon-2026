"""Integration tests for DurableWorker and §11 lifecycle write routes (B10)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from app.adapters.storage.postgres import PostgresDatabase
from app.adapters.storage.seed import seed_database
from app.api.main import create_app
from app.core.domain.enums import Role
from app.worker.main import DurableWorker, SimulatedClusterRemediationPort
from fastapi.testclient import TestClient
from sqlalchemy import text


@pytest.fixture(scope="module")
def db() -> Iterator[PostgresDatabase]:
    database = PostgresDatabase(prefer_pooled=False)
    seed_database(database)
    yield database
    database.dispose()


def _cleanup(db: PostgresDatabase, prefix: str, worker_id: str | None = None) -> None:
    like_pat = f"{prefix}%"
    with db.transaction() as conn:
        conn.execute(
            text(
                "DELETE FROM outbox_jobs WHERE id LIKE :p OR dispatch_key LIKE :p "
                "OR payload->>'incident_id' LIKE :p"
            ),
            {"p": like_pat},
        )
        conn.execute(text("DELETE FROM verifications WHERE incident_id LIKE :p"), {"p": like_pat})
        conn.execute(
            text(
                "DELETE FROM approvals WHERE plan_id IN "
                "(SELECT id FROM remediation_plans WHERE incident_id LIKE :p)"
            ),
            {"p": like_pat},
        )
        conn.execute(
            text("DELETE FROM remediation_actions WHERE incident_id LIKE :p"),
            {"p": like_pat},
        )
        conn.execute(
            text("DELETE FROM remediation_plans WHERE incident_id LIKE :p"),
            {"p": like_pat},
        )
        conn.execute(text("DELETE FROM attributions WHERE incident_id LIKE :p"), {"p": like_pat})
        conn.execute(text("DELETE FROM incidents WHERE id LIKE :p"), {"p": like_pat})
        conn.execute(
            text("DELETE FROM domain_events WHERE entity_id LIKE :p OR stream_id LIKE :p"),
            {"p": like_pat},
        )
        if worker_id:
            conn.execute(
                text("DELETE FROM worker_heartbeats WHERE worker_id = :wid"),
                {"wid": worker_id},
            )
        conn.execute(
            text(
                "UPDATE audit_sequence_state "
                "SET last_seq = COALESCE((SELECT MAX(audit_seq) FROM domain_events), 0) "
                "WHERE singleton_id = 1"
            )
        )


def _insert_attributed_incident(db: PostgresDatabase, inc_id: str) -> None:
    now = datetime.now(UTC)
    with db.transaction() as conn:
        conn.execute(
            text(
                """
                INSERT INTO incidents (
                    id, service_id, summary, severity, severity_reason, status,
                    decision_state, autonomy_level, error_budget_consumed,
                    error_budget_remaining, version, created_at, updated_at
                )
                VALUES (
                    :id, 'ledger-service', 'Synthetic lifecycle test',
                    'SEV-1', 'Tier 1 burn', 'ATTRIBUTED', 'CONFIRMED', 'L1',
                    0.01, 0.99, 1, :now, :now
                )
                """
            ),
            {"id": inc_id, "now": now},
        )


def test_full_lifecycle_worker_idempotency_replay_and_premature_closure(
    db: PostgresDatabase,
) -> None:
    prefix = f"B10E2E-{uuid.uuid4().hex[:8]}"
    inc_id = f"{prefix}-INC"
    worker_id = f"{prefix}-WORKER"
    _insert_attributed_incident(db, inc_id)

    remediation = SimulatedClusterRemediationPort()
    worker = DurableWorker(db, worker_id=worker_id, remediation=remediation)

    try:
        with TestClient(create_app(db=db)) as client:
            sre_tok = client.post("/auth/switch-role", json={"role": Role.SRE.value}).json()[
                "token"
            ]
            plat_tok = client.post(
                "/auth/switch-role", json={"role": Role.PLATFORM_ENGINEER.value}
            ).json()["token"]
            sre_hdr = {"Authorization": f"Bearer {sre_tok}"}
            plat_hdr = {"Authorization": f"Bearer {plat_tok}"}

            # 1. Propose plan -> 201 AWAITING_APPROVAL
            plan_res = client.post(
                f"/incidents/{inc_id}/plans",
                headers=sre_hdr,
                json={
                    "actor": "sre-demo",
                    "actions": [
                        {
                            "ladder_level": "roll_back",
                            "action": "roll_back",
                            "target": "DestinationRule/ledger-service",
                            "args": {"maxConnections": 200},
                            "idempotency_class": "non_idempotent",
                            "reversibility": "reversible",
                            "blast_radius": ["ledger-service"],
                            "idempotency_key": f"{prefix}-IDEM",
                        }
                    ],
                },
            )
            assert plan_res.status_code == 201
            plan_body = plan_res.json()
            plan_id = plan_body["plan_id"]
            act = plan_body["actions"][0]
            action_id = act["action_id"]
            args_digest = act["args_digest"]

            # 2. Premature closure before verification -> 409 VERIFICATION_REQUIRED
            premature = client.post(
                f"/incidents/{inc_id}/closure",
                headers=sre_hdr,
                json={"actor": "sre-demo", "note": "Premature close attempt"},
            )
            assert premature.status_code == 409
            assert premature.json()["error"] == "VERIFICATION_REQUIRED"

            # 3. Execute before approval -> 409 APPROVAL_REQUIRED + action_refused
            unapproved = client.post(
                f"/incidents/{inc_id}/actions",
                headers=sre_hdr,
                json={
                    "plan_id": plan_id,
                    "action_id": action_id,
                    "action": "roll_back",
                    "target": "DestinationRule/ledger-service",
                    "actor": "sre-demo",
                    "idempotency_key": f"{prefix}-IDEM",
                },
            )
            assert unapproved.status_code == 409
            assert unapproved.json()["error"] == "APPROVAL_REQUIRED"

            # 4. Approve plan -> 200
            apr_res = client.post(
                f"/incidents/{inc_id}/approvals",
                headers=plat_hdr,
                json={
                    "plan_id": plan_id,
                    "action_id": action_id,
                    "decision": "approved",
                    "args_digest": args_digest,
                    "rationale": "Verified safe rollback",
                    "actor": "platform-demo",
                },
            )
            assert apr_res.status_code == 200
            assert apr_res.json()["approval_state"] == "APPROVED"

            # 5. Execute action -> 202 QUEUED
            exec_res = client.post(
                f"/incidents/{inc_id}/actions",
                headers=plat_hdr,
                json={
                    "plan_id": plan_id,
                    "action_id": action_id,
                    "action": "roll_back",
                    "target": "DestinationRule/ledger-service",
                    "actor": "platform-demo",
                    "idempotency_key": f"{prefix}-IDEM",
                },
            )
            assert exec_res.status_code == 202
            assert exec_res.json()["status"] == "QUEUED"
            assert exec_res.json()["replayed"] is False

            # 6. Worker leases & processes job -> EXECUTED + heartbeat visible in /health/ready
            processed = asyncio.run(worker.run_once())
            assert processed is True
            ready = client.get("/health/ready")
            assert ready.status_code == 200
            assert ready.json()["worker"]["status"] == "ok"

            # 7. Verification (cause_removed + symptom_resolved + hold >= 120 + coverage >= 95%)
            ver_res = client.post(
                f"/incidents/{inc_id}/verification",
                headers=sre_hdr,
                json={
                    "cause_removed": True,
                    "symptom_resolved": True,
                    "hold_seconds": 180,
                    "coverage_pct": 98.5,
                    "before_sli": 0.91,
                    "after_sli": 0.9995,
                    "actor": "sre-demo",
                },
            )
            assert ver_res.status_code == 200
            assert ver_res.json()["cause_removed"] is True
            assert ver_res.json()["symptom_resolved"] is True

            # 8. Close incident -> RESOLVED
            close_res = client.post(
                f"/incidents/{inc_id}/closure",
                headers=sre_hdr,
                json={"actor": "sre-demo", "note": "Verified healthy after hold"},
            )
            assert close_res.status_code == 200
            assert close_res.json()["status"] == "RESOLVED"

            # 9. Replay identical idempotency_key AFTER RESOLVED -> 200 replayed=True
            replay_res = client.post(
                f"/incidents/{inc_id}/actions",
                headers=plat_hdr,
                json={
                    "plan_id": plan_id,
                    "action_id": action_id,
                    "action": "roll_back",
                    "target": "DestinationRule/ledger-service",
                    "actor": "platform-demo",
                    "idempotency_key": f"{prefix}-IDEM",
                },
            )
            assert replay_res.status_code == 200
            replay_body = replay_res.json()
            assert replay_body["replayed"] is True
            assert replay_body["original_outcome"] is not None

            hist = client.get(f"/history/{inc_id}", headers=sre_hdr).json()
            ev_types = [e["event_type"] for e in hist]
            assert "action_refused" in ev_types
            assert "action_executed" in ev_types
            assert "action_replayed" in ev_types
            assert "incident_resolved" in ev_types
    finally:
        _cleanup(db, prefix, worker_id=worker_id)


def test_worked_failing_action_and_case_m_metastable_storm(
    db: PostgresDatabase,
    worked_failing_action_payload: dict[str, str],
) -> None:
    prefix = f"B10FAIL-{uuid.uuid4().hex[:8]}"
    inc_fail = f"{prefix}-INC-1"
    inc_storm = f"{prefix}-INC-2"
    now = datetime.now(UTC)

    try:
        with db.transaction() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO incidents (
                        id, service_id, summary, severity, severity_reason, status,
                        decision_state, autonomy_level, error_budget_consumed,
                        error_budget_remaining, version, created_at, updated_at
                    )
                    VALUES
                        (:i1, 'ledger-service', 'Worked failing action', 'SEV-1', 'Burn',
                         'AWAITING_APPROVAL', 'CONFIRMED', 'L1', 0.01, 0.99, 1, :now, :now),
                        (:i2, 'payments-api', 'Case M metastable storm', 'SEV-1', 'Retry storm',
                         'EXECUTING', 'CONFIRMED', 'L2', 0.05, 0.95, 1, :now, :now)
                    """
                ),
                {"i1": inc_fail, "i2": inc_storm, "now": now},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO remediation_plans (
                        id, incident_id, ladder_level, approval_state, safety_verdict
                    )
                    VALUES (:plan_id, :inc_id, 'roll_back', 'PENDING', '{}'::jsonb)
                    """
                ),
                {"plan_id": f"{prefix}-PLAN", "inc_id": inc_fail},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO remediation_actions (
                        id, plan_id, incident_id, ladder_level, action, target,
                        args, args_digest, idempotency_key, idempotency_class,
                        reversibility, blast_radius, requires_approval
                    )
                    VALUES (
                        :act_id, :plan_id, :inc_id, 'roll_back', 'roll_back',
                        'DestinationRule/ledger-service', '{}'::jsonb, 'deadbeef',
                        :idem, 'non_idempotent', 'reversible', '["ledger-service"]'::jsonb, true
                    )
                    """
                ),
                {
                    "act_id": f"{prefix}-ACT",
                    "plan_id": f"{prefix}-PLAN",
                    "inc_id": inc_fail,
                    "idem": f"{prefix}-KEY",
                },
            )

        with TestClient(create_app(db=db)) as client:
            sre_tok = client.post("/auth/switch-role", json={"role": Role.SRE.value}).json()[
                "token"
            ]
            sre_hdr = {"Authorization": f"Bearer {sre_tok}"}

            # PS §12 worked failing body structure -> 409 + action_refused
            failing_body = dict(worked_failing_action_payload)
            failing_body["plan_id"] = f"{prefix}-PLAN"
            failing_body["action_id"] = f"{prefix}-ACT"
            failing_body["idempotency_key"] = f"{prefix}-KEY"
            fail_res = client.post(
                f"/incidents/{inc_fail}/actions",
                headers=sre_hdr,
                json=failing_body,
            )
            assert fail_res.status_code == 409
            assert fail_res.json()["error"] == "APPROVAL_REQUIRED"
            assert any(
                e["event_type"] == "action_refused"
                for e in client.get(f"/history/{inc_fail}", headers=sre_hdr).json()
            )

            # Case M metastable storm: cause_removed=True, after_sli still degraded, retry_amp=3.5
            storm_res = client.post(
                f"/incidents/{inc_storm}/verification",
                headers=sre_hdr,
                json={
                    "cause_removed": True,
                    "symptom_resolved": False,
                    "hold_seconds": 150,
                    "coverage_pct": 99.0,
                    "before_sli": 0.85,
                    "after_sli": 0.90,
                    "retry_amplification": 3.5,
                    "actor": "sre-demo",
                },
            )
            assert storm_res.status_code == 200
            storm_body = storm_res.json()
            assert storm_body["cause_removed"] is True
            assert storm_body["symptom_resolved"] is False
            assert storm_body["metastable_storm_detected"] is True
            assert storm_body["status"] == "PLANNING"
            assert Decimal(str(len(storm_body["proposed_next_step"] or ""))) > 0
    finally:
        _cleanup(db, prefix)


def test_worker_reconciles_on_retry_after_simulated_crash(db: PostgresDatabase) -> None:
    prefix = f"B10REC-{uuid.uuid4().hex[:8]}"
    inc_id = f"{prefix}-INC"
    worker_id = f"{prefix}-WORKER"
    now = datetime.now(UTC)

    class _CountingPort(SimulatedClusterRemediationPort):
        def __init__(self) -> None:
            super().__init__()
            self.execute_calls = 0
            self.reconcile_calls = 0

        async def reconcile(self, idempotency_key: str) -> Any:
            self.reconcile_calls += 1
            return await super().reconcile(idempotency_key)

    port = _CountingPort()
    worker = DurableWorker(db, worker_id=worker_id, remediation=port)

    try:
        _insert_attributed_incident(db, inc_id)
        with db.transaction() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO remediation_plans (
                        id, incident_id, ladder_level, approval_state, safety_verdict
                    )
                    VALUES (:pid, :iid, 'circuit_break', 'APPROVED', '{}'::jsonb)
                    """
                ),
                {"pid": f"{prefix}-PLAN", "iid": inc_id},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO remediation_actions (
                        id, plan_id, incident_id, ladder_level, action, target,
                        args, args_digest, idempotency_key, idempotency_class,
                        reversibility, blast_radius, requires_approval, execution_state
                    )
                    VALUES (
                        :aid, :pid, :iid, 'circuit_break', 'circuit_break', 'payments-api',
                        '{}'::jsonb, 'abc', :idem, 'idempotent', 'reversible',
                        '["payments-api"]'::jsonb, false, 'QUEUED'
                    )
                    """
                ),
                {
                    "aid": f"{prefix}-ACT",
                    "pid": f"{prefix}-PLAN",
                    "iid": inc_id,
                    "idem": f"{prefix}-IDEM",
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO domain_events (
                        audit_seq, id, stream_id, stream_seq, entity_id, event_type,
                        stage, actor, role, timestamp, note
                    )
                    SELECT COALESCE(MAX(audit_seq), 0) + 1, :eid, :iid, 1, :iid,
                           'plan_proposed', 'decide', 'sre-demo', 'sre', :now, 'seed event'
                    FROM domain_events
                    """
                ),
                {"eid": f"{prefix}-EVT", "iid": inc_id, "now": now},
            )
            conn.execute(
                text(
                    "UPDATE audit_sequence_state "
                    "SET last_seq = (SELECT MAX(audit_seq) FROM domain_events) "
                    "WHERE singleton_id = 1"
                )
            )
            conn.execute(
                text(
                    """
                    INSERT INTO outbox_jobs (
                        id, dispatch_key, job_type, event_id, payload, state,
                        attempts, available_at
                    )
                    VALUES (
                        :jid, :dk, 'execute_action', :eid, CAST(:payload AS jsonb),
                        'PENDING', 1, :avail
                    )
                    """
                ),
                {
                    "jid": f"{prefix}-JOB",
                    "dk": f"{prefix}-DK",
                    "eid": f"{prefix}-EVT",
                    "payload": f'{{"incident_id": "{inc_id}", "action_id": "{prefix}-ACT"}}',
                    "avail": now - timedelta(seconds=1),
                },
            )

        assert asyncio.run(worker.run_once()) is True
        assert port.reconcile_calls == 1
    finally:
        _cleanup(db, prefix, worker_id=worker_id)

"""Specification contract tests for all 14 mandated §11-§12 HTTP endpoints."""

from __future__ import annotations

from typing import Any

from app.core.domain.enums import ErrorCode, Role

MANDATED_ROUTES: tuple[tuple[str, str], ...] = (
    ("GET", "/services"),
    ("GET", "/slo"),
    ("GET", "/observations"),
    ("GET", "/incidents"),
    ("GET", "/incidents/{id}"),
    ("POST", "/incidents/{id}/attribution"),
    ("PATCH", "/incidents/{id}"),
    ("POST", "/incidents/{id}/plans"),
    ("POST", "/incidents/{id}/approvals"),
    ("POST", "/incidents/{id}/actions"),
    ("POST", "/incidents/{id}/verification"),
    ("POST", "/incidents/{id}/closure"),
    ("GET", "/revisions"),
    ("GET", "/history/{entity_id}"),
)


def test_mandated_14_routes_and_worked_payloads_match_spec(
    worked_attribution_payload: dict[str, Any],
    worked_failing_action_payload: dict[str, Any],
) -> None:
    """Verify §11 route inventory and §12 worked payloads match spec verbatim."""
    assert len(MANDATED_ROUTES) == 14
    assert worked_attribution_payload["object_kind"] == "DestinationRule"
    assert worked_attribution_payload["object_name"] == "ledger-service"
    assert worked_attribution_payload["change_event"] == "a41f9c2"
    assert len(worked_attribution_payload["ruled_out"]) == 2

    assert worked_failing_action_payload["plan_id"] == "PLAN-009"
    assert worked_failing_action_payload["action_id"] == "ACT-003"
    assert worked_failing_action_payload["idempotency_key"] == "revert-ledger-maxconn"
    assert len(Role) == 6
    assert len(ErrorCode) == 9


def test_all_14_mandated_endpoints_live_happy_paths(
    worked_attribution_payload: dict[str, Any],
) -> None:
    """Unskipped in B06/B10: verify all 14 mandated endpoints mounted verbatim at /."""
    import asyncio
    import uuid
    from datetime import UTC, datetime

    from app.adapters.storage.postgres import PostgresDatabase
    from app.adapters.storage.seed import seed_database
    from app.api.main import create_app
    from app.worker.main import DurableWorker, SimulatedClusterRemediationPort
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    prefix = f"MAND14-{uuid.uuid4().hex[:8]}"
    inc_id = f"{prefix}-INC"
    worker_id = f"{prefix}-W"
    db = PostgresDatabase(prefer_pooled=False)
    seed_database(db)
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
                    VALUES (
                        :id, 'ledger-service', 'Mandated 14 endpoints test',
                        'SEV-1', 'Burn', 'ATTRIBUTING', 'UNCONFIRMED', 'L1',
                        0.01, 0.99, 1, :now, :now
                    )
                    """
                ),
                {"id": inc_id, "now": now},
            )

        worker = DurableWorker(
            db,
            worker_id=worker_id,
            remediation=SimulatedClusterRemediationPort(),
        )
        with TestClient(create_app(db=db)) as client:
            sre_tok = client.post(
                "/auth/switch-role", json={"role": Role.SRE.value}
            ).json()["token"]
            plat_tok = client.post(
                "/auth/switch-role", json={"role": Role.PLATFORM_ENGINEER.value}
            ).json()["token"]
            sre_hdr = {"Authorization": f"Bearer {sre_tok}"}
            plat_hdr = {"Authorization": f"Bearer {plat_tok}"}

            assert client.get("/services", headers=sre_hdr).status_code == 200
            assert client.get("/slo", headers=sre_hdr).status_code == 200
            assert client.get("/observations", headers=sre_hdr).status_code == 200
            assert client.get("/incidents", headers=sre_hdr).status_code == 200
            assert client.get(f"/incidents/{inc_id}", headers=sre_hdr).status_code == 200
            assert client.get("/revisions", headers=sre_hdr).status_code == 200

            attr_res = client.post(
                f"/incidents/{inc_id}/attribution",
                headers=sre_hdr,
                json=worked_attribution_payload,
            )
            assert attr_res.status_code == 200

            patch_res = client.patch(
                f"/incidents/{inc_id}",
                headers=sre_hdr,
                json={"severity": "SEV-1", "severity_reason": "Confirmed", "reason": "Keep SEV-1"},
            )
            assert patch_res.status_code == 200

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
            plan_id = plan_res.json()["plan_id"]
            act = plan_res.json()["actions"][0]

            apr_res = client.post(
                f"/incidents/{inc_id}/approvals",
                headers=plat_hdr,
                json={
                    "plan_id": plan_id,
                    "action_id": act["action_id"],
                    "decision": "approved",
                    "args_digest": act["args_digest"],
                    "rationale": "Approved",
                    "actor": "platform-demo",
                },
            )
            assert apr_res.status_code == 200

            act_res = client.post(
                f"/incidents/{inc_id}/actions",
                headers=plat_hdr,
                json={
                    "plan_id": plan_id,
                    "action_id": act["action_id"],
                    "action": "roll_back",
                    "target": "DestinationRule/ledger-service",
                    "actor": "platform-demo",
                    "idempotency_key": f"{prefix}-IDEM",
                },
            )
            assert act_res.status_code == 202
            assert asyncio.run(worker.run_once()) is True

            ver_res = client.post(
                f"/incidents/{inc_id}/verification",
                headers=sre_hdr,
                json={
                    "cause_removed": True,
                    "symptom_resolved": True,
                    "hold_seconds": 150,
                    "coverage_pct": 99.0,
                    "before_sli": 0.9,
                    "after_sli": 0.9999,
                    "actor": "sre-demo",
                },
            )
            assert ver_res.status_code == 200

            close_res = client.post(
                f"/incidents/{inc_id}/closure",
                headers=sre_hdr,
                json={"actor": "sre-demo", "note": "All 14 mandated routes ok"},
            )
            assert close_res.status_code == 200

            hist_res = client.get(f"/history/{inc_id}", headers=sre_hdr)
            assert hist_res.status_code == 200
            assert len(hist_res.json()) >= 5
    finally:
        with db.transaction() as conn:
            conn.execute(
                text(
                    "DELETE FROM outbox_jobs WHERE payload->>'incident_id' = :iid"
                ),
                {"iid": inc_id},
            )
            conn.execute(
                text("DELETE FROM verifications WHERE incident_id = :iid"),
                {"iid": inc_id},
            )
            conn.execute(
                text(
                    "DELETE FROM approvals WHERE plan_id IN "
                    "(SELECT id FROM remediation_plans WHERE incident_id = :iid)"
                ),
                {"iid": inc_id},
            )
            conn.execute(
                text("DELETE FROM remediation_actions WHERE incident_id = :iid"),
                {"iid": inc_id},
            )
            conn.execute(
                text("DELETE FROM remediation_plans WHERE incident_id = :iid"),
                {"iid": inc_id},
            )
            conn.execute(
                text("DELETE FROM attributions WHERE incident_id = :iid"),
                {"iid": inc_id},
            )
            conn.execute(text("DELETE FROM incidents WHERE id = :iid"), {"iid": inc_id})
            conn.execute(
                text("DELETE FROM domain_events WHERE entity_id = :iid OR stream_id = :iid"),
                {"iid": inc_id},
            )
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
        db.dispose()


def test_validation_order_idempotency_before_state_preconditions() -> None:
    """Unskipped in B10: replay after VERIFYING/RESOLVED returns 200, not 409."""
    import uuid
    from datetime import UTC, datetime

    from app.adapters.storage.postgres import PostgresDatabase
    from app.api.main import create_app
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    prefix = f"IDEM-{uuid.uuid4().hex[:8]}"
    inc_id = f"{prefix}-INC"
    db = PostgresDatabase(prefer_pooled=False)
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
                    VALUES (
                        :id, 'ledger-service', 'Resolved incident replay check',
                        'SEV-1', 'Burn', 'RESOLVED', 'CONFIRMED', 'L2',
                        0.01, 0.99, 1, :now, :now
                    )
                    """
                ),
                {"id": inc_id, "now": now},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO remediation_plans (
                        id, incident_id, ladder_level, approval_state, safety_verdict
                    )
                    VALUES (:pid, :iid, 'roll_back', 'APPROVED', '{}'::jsonb)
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
                        reversibility, blast_radius, requires_approval, execution_state,
                        outcome_payload
                    )
                    VALUES (
                        :aid, :pid, :iid, 'roll_back', 'roll_back',
                        'DestinationRule/ledger-service', '{}'::jsonb, 'abc',
                        :idem, 'non_idempotent', 'reversible',
                        '["ledger-service"]'::jsonb, true, 'EXECUTED',
                        '{"status": "executed", "saved": true}'::jsonb
                    )
                    """
                ),
                {
                    "aid": f"{prefix}-ACT",
                    "pid": f"{prefix}-PLAN",
                    "iid": inc_id,
                    "idem": f"{prefix}-KEY",
                },
            )

        with TestClient(create_app(db=db)) as client:
            plat_tok = client.post(
                "/auth/switch-role", json={"role": Role.PLATFORM_ENGINEER.value}
            ).json()["token"]
            plat_hdr = {"Authorization": f"Bearer {plat_tok}"}
            res = client.post(
                f"/incidents/{inc_id}/actions",
                headers=plat_hdr,
                json={
                    "plan_id": f"{prefix}-PLAN",
                    "action_id": f"{prefix}-ACT",
                    "action": "roll_back",
                    "target": "DestinationRule/ledger-service",
                    "actor": "platform-demo",
                    "idempotency_key": f"{prefix}-KEY",
                },
            )
            assert res.status_code == 200
            body = res.json()
            assert body["replayed"] is True
            assert body["original_outcome"] == {"status": "executed", "saved": True}
    finally:
        with db.transaction() as conn:
            conn.execute(
                text("DELETE FROM remediation_actions WHERE incident_id = :iid"),
                {"iid": inc_id},
            )
            conn.execute(
                text("DELETE FROM remediation_plans WHERE incident_id = :iid"),
                {"iid": inc_id},
            )
            conn.execute(text("DELETE FROM incidents WHERE id = :iid"), {"iid": inc_id})
            conn.execute(
                text("DELETE FROM domain_events WHERE entity_id = :iid OR stream_id = :iid"),
                {"iid": inc_id},
            )
            conn.execute(
                text(
                    "UPDATE audit_sequence_state "
                    "SET last_seq = COALESCE((SELECT MAX(audit_seq) FROM domain_events), 0) "
                    "WHERE singleton_id = 1"
                )
            )
        db.dispose()


def test_distinct_409_error_codes_and_section_12_shape() -> None:
    """Unskipped in B06/B10: verify APPROVAL_REQUIRED, INVALID_STATE_TRANSITION, etc."""
    import uuid
    from datetime import UTC, datetime

    from app.adapters.storage.postgres import PostgresDatabase
    from app.api.main import create_app
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    prefix = f"ERR409-{uuid.uuid4().hex[:8]}"
    inc_id = f"{prefix}-INC"
    db = PostgresDatabase(prefer_pooled=False)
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
                    VALUES (
                        :id, 'ledger-service', 'Distinct 409 codes check',
                        'SEV-1', 'Burn', 'DETECTED', 'UNCONFIRMED', 'L1',
                        0.01, 0.99, 1, :now, :now
                    )
                    """
                ),
                {"id": inc_id, "now": now},
            )

        with TestClient(create_app(db=db)) as client:
            sre_tok = client.post(
                "/auth/switch-role", json={"role": Role.SRE.value}
            ).json()["token"]
            sre_hdr = {"Authorization": f"Bearer {sre_tok}"}
            r_trans = client.patch(
                f"/incidents/{inc_id}",
                headers=sre_hdr,
                json={"status": "EXECUTING", "reason": "Illegal jump"},
            )
            assert r_trans.status_code == 409
            assert r_trans.json()["error"] == ErrorCode.INVALID_STATE_TRANSITION.value
            assert set(r_trans.json().keys()) == {"error", "message", "detail"}

            r_ver = client.post(
                f"/incidents/{inc_id}/closure",
                headers=sre_hdr,
                json={"actor": "sre-demo", "note": "No verification"},
            )
            assert r_ver.status_code == 409
            assert r_ver.json()["error"] == ErrorCode.VERIFICATION_REQUIRED.value
            assert set(r_ver.json().keys()) == {"error", "message", "detail"}
    finally:
        with db.transaction() as conn:
            conn.execute(text("DELETE FROM incidents WHERE id = :iid"), {"iid": inc_id})
            conn.execute(
                text("DELETE FROM domain_events WHERE entity_id = :iid OR stream_id = :iid"),
                {"iid": inc_id},
            )
            conn.execute(
                text(
                    "UPDATE audit_sequence_state "
                    "SET last_seq = COALESCE((SELECT MAX(audit_seq) FROM domain_events), 0) "
                    "WHERE singleton_id = 1"
                )
            )
        db.dispose()


def test_rbac_viewer_403_on_mutating_endpoints() -> None:
    """Unskipped in B06: viewer role receives 403 naming required permission & holder."""
    from app.adapters.storage.postgres import PostgresDatabase
    from app.api.main import create_app
    from fastapi.testclient import TestClient

    db = PostgresDatabase(prefer_pooled=False)
    try:
        with TestClient(create_app(db=db)) as client:
            token_resp = client.post("/auth/switch-role", json={"role": Role.VIEWER.value})
            assert token_resp.status_code == 200
            headers = {"Authorization": f"Bearer {token_resp.json()['token']}"}

            patch_res = client.patch(
                "/incidents/INC-UNKNOWN",
                headers=headers,
                json={"severity": "SEV-1", "reason": "test"},
            )
            assert patch_res.status_code == 403
            patch_body = patch_res.json()
            assert patch_body["error"] == ErrorCode.FORBIDDEN.value
            assert "incident:change_severity" in patch_body["detail"]
            assert "sre" in patch_body["detail"]

            slo_res = client.put(
                "/slo/payments-api",
                headers=headers,
                json={"objective": "0.99"},
            )
            assert slo_res.status_code == 403
            slo_body = slo_res.json()
            assert slo_body["error"] == ErrorCode.FORBIDDEN.value
            assert "slo:write" in slo_body["detail"]
            assert "platform_engineer" in slo_body["detail"]
    finally:
        db.dispose()

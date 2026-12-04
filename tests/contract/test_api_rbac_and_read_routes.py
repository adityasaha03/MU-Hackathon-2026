"""Contract tests for FastAPI RBAC, §12 validation order, read/SLO/PATCH routes, and health."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.adapters.storage.postgres import PostgresDatabase
from app.adapters.storage.repositories import SloRepository
from app.adapters.storage.seed import seed_database
from app.api.main import create_app
from app.core.domain.enums import Role
from fastapi.testclient import TestClient
from sqlalchemy import text


@pytest.fixture(scope="module")
def db() -> Iterator[PostgresDatabase]:
    database = PostgresDatabase(prefer_pooled=False)
    seed_database(database)
    yield database
    database.dispose()


@pytest.fixture(scope="module")
def client(db: PostgresDatabase) -> Iterator[TestClient]:
    app = create_app(db=db)
    with TestClient(app) as tc:
        yield tc


def _cleanup_prefix(db: PostgresDatabase, prefix: str) -> None:
    like_pat = f"{prefix}%"
    with db.transaction() as conn:
        conn.execute(
            text("DELETE FROM request_observations WHERE run_id LIKE :p OR id LIKE :p"),
            {"p": like_pat},
        )
        conn.execute(
            text("DELETE FROM incidents WHERE id LIKE :p OR run_id LIKE :p"),
            {"p": like_pat},
        )
        conn.execute(
            text("DELETE FROM fixture_runs WHERE run_id LIKE :p"),
            {"p": like_pat},
        )
        conn.execute(
            text("DELETE FROM domain_events WHERE entity_id LIKE :p OR stream_id LIKE :p"),
            {"p": like_pat},
        )
        conn.execute(
            text(
                "UPDATE audit_sequence_state "
                "SET last_seq = COALESCE((SELECT MAX(audit_seq) FROM domain_events), 0) "
                "WHERE singleton_id = 1"
            )
        )


def _auth_header(client: TestClient, role: Role) -> dict[str, str]:
    resp = client.post("/auth/switch-role", json={"role": role.value})
    assert resp.status_code == 200
    token = resp.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_health_live_and_ready(client: TestClient, db: PostgresDatabase) -> None:
    live = client.get("/health/live")
    assert live.status_code == 200
    assert live.json()["status"] == "ok"

    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
    assert ready.json()["database"] == "ok"

    class _DownDb:
        async def async_ping(self) -> bool:
            return False

    down_app = create_app(db=_DownDb())  # type: ignore[arg-type]
    with TestClient(down_app) as down_client:
        down_ready = down_client.get("/health/ready")
        assert down_ready.status_code == 503
        body = down_ready.json()
        assert set(body.keys()) == {"error", "message", "detail"}
        assert body["error"] == "DEPENDENCY_UNAVAILABLE"


def test_auth_switch_role_and_me_all_6_roles(client: TestClient) -> None:
    unauth = client.get("/auth/me")
    assert unauth.status_code == 401
    assert set(unauth.json().keys()) == {"error", "message", "detail"}

    bad_token = client.get("/auth/me", headers={"Authorization": "Bearer invalid.token"})
    assert bad_token.status_code == 401

    for role in Role:
        headers = _auth_header(client, role)
        me = client.get("/auth/me", headers=headers)
        assert me.status_code == 200
        data = me.json()
        assert data["role"] == role.value
        assert "read:operational" in data["permissions"]


def test_validation_order_401_403_422_404_409(
    client: TestClient, db: PostgresDatabase
) -> None:
    prefix = f"B06VAL-{uuid.uuid4().hex[:8]}"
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
                        :id, 'ledger-service', 'Synthetic validation incident',
                        'SEV-1', 'Test', 'DETECTED', 'UNCONFIRMED', 'L1',
                        0.001, 0.999, 1, :now, :now
                    )
                    """
                ),
                {"id": f"{prefix}-INC", "now": now},
            )

        # 1. 401 before 403/422/404 even with invalid body and unknown ID
        r_401 = client.patch("/incidents/UNKNOWN-ID", json={})
        assert r_401.status_code == 401
        assert set(r_401.json().keys()) == {"error", "message", "detail"}

        # 2. 403 before 422/404 even with invalid body and unknown ID
        viewer_headers = _auth_header(client, Role.VIEWER)
        r_403 = client.patch("/incidents/UNKNOWN-ID", headers=viewer_headers, json={})
        assert r_403.status_code == 403
        body_403 = r_403.json()
        assert body_403["error"] == "FORBIDDEN"
        assert "incident:change_severity" in body_403["detail"]
        assert "sre" in body_403["detail"]

        # 3. 422 before 404 when authenticated as sre with invalid body
        sre_headers = _auth_header(client, Role.SRE)
        r_422 = client.patch("/incidents/UNKNOWN-ID", headers=sre_headers, json={})
        assert r_422.status_code == 422
        assert r_422.json()["error"] == "INVALID_INPUT"

        # 4. 404 before 409 when payload is valid but incident does not exist
        r_404 = client.patch(
            "/incidents/UNKNOWN-ID",
            headers=sre_headers,
            json={"status": "RESOLVED", "reason": "Try nonexistent"},
        )
        assert r_404.status_code == 404
        assert r_404.json()["error"] == "NOT_FOUND"

        # 5. 409 when incident exists but transition DETECTED -> RESOLVED is illegal
        r_409 = client.patch(
            f"/incidents/{prefix}-INC",
            headers=sre_headers,
            json={"status": "RESOLVED", "reason": "Illegal jump"},
        )
        assert r_409.status_code == 409
        assert r_409.json()["error"] in {"INVALID_STATE_TRANSITION", "VERIFICATION_REQUIRED"}

        # Valid PATCH: severity update + DETECTED -> ATTRIBUTING
        r_ok = client.patch(
            f"/incidents/{prefix}-INC",
            headers=sre_headers,
            json={
                "severity": "SEV-2",
                "severity_reason": "Updated severity",
                "status": "ATTRIBUTING",
                "reason": "Start attribution",
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["incident"]["severity"] == "SEV-2"
        assert r_ok.json()["incident"]["status"] == "ATTRIBUTING"

        # History & incremental /events cursor verification
        hist = client.get(f"/history/{prefix}-INC", headers=viewer_headers)
        assert hist.status_code == 200
        assert len(hist.json()) == 1
        seq = hist.json()[0]["audit_seq"]

        ev_res = client.get(f"/events?after={seq - 1}", headers=viewer_headers)
        assert ev_res.status_code == 200
        assert any(e["entity_id"] == f"{prefix}-INC" for e in ev_res.json()["events"])
    finally:
        _cleanup_prefix(db, prefix)


def test_services_slo_recomputation_observations_and_incidents(
    client: TestClient, db: PostgresDatabase
) -> None:
    prefix = f"B06SLO-{uuid.uuid4().hex[:8]}"
    now = datetime.now(UTC)
    slo_repo = SloRepository(db)
    orig_slo = slo_repo.get_by_service("payments-api")
    assert orig_slo is not None

    try:
        with db.transaction() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO fixture_runs (
                        run_id, scenario_code, adapter_mode, window_start, window_end, source_digest
                    )
                    VALUES (:run_id, 'A', 'fixture', :ws, :we, 'sha256-b06')
                    """
                ),
                {"run_id": f"{prefix}-RUN", "ws": now - timedelta(minutes=10), "we": now},
            )
            obs_rows = [
                {
                    "id": f"{prefix}-OBS-{idx:03d}",
                    "run_id": f"{prefix}-RUN",
                    "raw_req_id": f"REQ-{idx:05d}",
                    "req_ident": f"cust-{idx:05d}",
                    "ts": now - timedelta(seconds=120 - idx),
                    "outcome": "error" if idx < 6 else "success",
                }
                for idx in range(120)
            ]
            conn.execute(
                text(
                    """
                    INSERT INTO request_observations (
                        id, run_id, raw_req_id, request_identity, timestamp, route,
                        service, is_known_service, outcome, attempt_number,
                        is_canary, mesh_rejected, latency_ms, merchant_id
                    )
                    VALUES (
                        :id, :run_id, :raw_req_id, :req_ident, :ts, '/v1/payments/charge',
                        'payments-api', true, :outcome, 1, false, false, 120, 'M-001'
                    )
                    """
                ),
                obs_rows,
            )
            conn.execute(
                text(
                    """
                    INSERT INTO incidents (
                        id, service_id, summary, severity, severity_reason, status,
                        decision_state, autonomy_level, error_budget_consumed,
                        error_budget_remaining, version, created_at, updated_at
                    )
                    VALUES (
                        :id, 'payments-api', 'Synthetic payments incident',
                        'SEV-1', 'Tier 1 burn', 'DETECTED', 'UNCONFIRMED', 'L1',
                        0.02, 0.98, 1, :now, :now
                    )
                    """
                ),
                {"id": f"{prefix}-INC", "now": now},
            )

        viewer_headers = _auth_header(client, Role.VIEWER)
        platform_headers = _auth_header(client, Role.PLATFORM_ENGINEER)

        svcs = client.get("/services", headers=viewer_headers)
        assert svcs.status_code == 200
        assert any(s["id"] == "payments-api" for s in svcs.json())

        slo_before = client.get("/slo", headers=viewer_headers)
        assert slo_before.status_code == 200
        pay_before = next(s for s in slo_before.json() if s["service"] == "payments-api")
        assert pay_before["current_evaluation"] is not None
        consumed_before = Decimal(pay_before["current_evaluation"]["error_budget_consumed"])
        remaining_before = Decimal(pay_before["current_evaluation"]["error_budget_remaining"])

        # PUT /slo/payments-api changing objective 0.999 -> 0.99 recomputes from stored data
        put_res = client.put(
            "/slo/payments-api",
            headers=platform_headers,
            json={"objective": "0.99"},
        )
        assert put_res.status_code == 200
        pay_after = put_res.json()
        assert Decimal(pay_after["objective"]) == Decimal("0.990000")
        consumed_after = Decimal(pay_after["current_evaluation"]["error_budget_consumed"])
        remaining_after = Decimal(pay_after["current_evaluation"]["error_budget_remaining"])
        assert consumed_after < consumed_before
        assert remaining_after > remaining_before

        obs_res = client.get(
            f"/observations?service=payments-api&run_id={prefix}-RUN&kind=request&limit=20",
            headers=viewer_headers,
        )
        assert obs_res.status_code == 200
        assert len(obs_res.json()["requests"]) == 20

        inc_list = client.get("/incidents?service=payments-api", headers=viewer_headers)
        assert inc_list.status_code == 200
        assert any(i["id"] == f"{prefix}-INC" for i in inc_list.json())

        inc_detail = client.get(f"/incidents/{prefix}-INC", headers=viewer_headers)
        assert inc_detail.status_code == 200
        assert inc_detail.json()["incident"]["id"] == f"{prefix}-INC"
        assert inc_detail.json()["indicator"] is not None

        inc_missing = client.get("/incidents/DOES-NOT-EXIST", headers=viewer_headers)
        assert inc_missing.status_code == 404
    finally:
        with db.transaction() as conn:
            conn.execute(
                text(
                    "DELETE FROM slo_config_history "
                    "WHERE slo_id = :slo_id AND config_version > :orig_ver"
                ),
                {"slo_id": orig_slo.id, "orig_ver": orig_slo.version},
            )
            conn.execute(
                text(
                    """
                    UPDATE slo_configs
                    SET objective = :obj, config_version = :ver
                    WHERE id = :slo_id
                    """
                ),
                {
                    "slo_id": orig_slo.id,
                    "obj": orig_slo.objective,
                    "ver": orig_slo.version,
                },
            )
        _cleanup_prefix(db, prefix)

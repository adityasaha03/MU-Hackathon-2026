"""Mandatory §19 Chaos & HA Failover suite (T03): API replica, Worker, Telemetry, LLM."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from app.adapters.reasoning.gemini_adapter import GeminiReasoningAdapter
from app.adapters.reasoning.rules_adapter import RulesReasoningAdapter
from app.adapters.storage.audit_store import PostgresAuditStore
from app.adapters.storage.outbox import OutboxRepository
from app.adapters.storage.postgres import PostgresDatabase
from app.adapters.storage.seed import seed_database
from app.adapters.telemetry import CircuitBreaker
from app.adapters.telemetry.loki_adapter import LokiLogAdapter
from app.adapters.telemetry.prometheus_adapter import PrometheusMetricsAdapter
from app.adapters.telemetry.self_observability import SelfObservabilityRegistry
from app.adapters.telemetry.tempo_adapter import TempoTraceAdapter
from app.api.main import create_app
from app.core.domain.enums import HistoryEventType, Role
from app.core.events.types import DomainEvent
from app.worker.main import DurableWorker, SimulatedClusterRemediationPort
from fastapi.testclient import TestClient
from sqlalchemy import text


@pytest.fixture(scope="module")
def db() -> Iterator[PostgresDatabase]:
    database = PostgresDatabase(prefer_pooled=False)
    seed_database(database)
    yield database
    database.dispose()


def test_chaos_api_replica_failover(db: PostgresDatabase) -> None:
    """Kill api-1 DB -> /health/ready returns 503 for HAProxy while api-2 serves 200."""

    class _DownDb:
        async def async_ping(self) -> bool:
            return False

    app_1 = create_app(db=_DownDb())  # type: ignore[arg-type]
    app_2 = create_app(db=db)

    with TestClient(app_1) as c1, TestClient(app_2) as c2:
        r1 = c1.get("/health/ready")
        assert r1.status_code == 503
        assert r1.json()["error"] == "DEPENDENCY_UNAVAILABLE"

        r2 = c2.get("/health/ready")
        assert r2.status_code == 200
        assert r2.json()["status"] == "ready"

        tok = c2.post("/auth/switch-role", json={"role": Role.VIEWER.value}).json()["token"]
        svcs = c2.get("/services", headers={"Authorization": f"Bearer {tok}"})
        assert svcs.status_code == 200
        assert len(svcs.json()) >= 8


def test_chaos_worker_crash_and_lease_reclaim_no_duplicate_action(
    db: PostgresDatabase,
) -> None:
    """Kill worker-a mid-lease -> worker-b reclaims after expiry and fences stale worker-a."""
    prefix = f"T03WRK-{uuid.uuid4().hex[:8]}"
    inc_id = f"{prefix}-INC"
    now = datetime.now(UTC)
    audit_store = PostgresAuditStore(db)
    outbox = OutboxRepository(db)

    class _CountingPort(SimulatedClusterRemediationPort):
        def __init__(self) -> None:
            super().__init__()
            self.reconcile_calls = 0

        async def reconcile(self, idempotency_key: str) -> object:  # type: ignore[override]
            self.reconcile_calls += 1
            return await super().reconcile(idempotency_key)

    port = _CountingPort()
    worker_b = DurableWorker(db, worker_id=f"{prefix}-WB", remediation=port)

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
                        :id, 'ledger-service', 'Chaos worker failover test',
                        'SEV-1', 'Burn', 'EXECUTING', 'CONFIRMED', 'L2',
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

        ev = DomainEvent(
            event_id=f"{prefix}-EVT",
            stream_id=inc_id,
            sequence=1,
            entity_id=inc_id,
            event_type=HistoryEventType.PLAN_PROPOSED,
            stage="decide",
            actor="sre-demo",
            role=Role.SRE,
            timestamp=now,
            note="Chaos worker seed",
        )
        audit_store.append_event(ev)

        job = outbox.enqueue(
            job_id=f"{prefix}-JOB",
            dispatch_key=f"{prefix}-DK",
            job_type="execute_action",
            event_id=ev.event_id,
            payload={"incident_id": inc_id, "action_id": f"{prefix}-ACT", "actor": "sre-demo"},
            available_at=now - timedelta(seconds=10),
        )

        # worker-a leases with 1s TTL and simulates crash
        leased_a = outbox.lease_next(
            worker_id=f"{prefix}-WA",
            lease_seconds=1,
            now=now - timedelta(seconds=5),
        )
        assert leased_a is not None
        assert leased_a.lease_token == 1

        # worker-b reclaims expired lease and executes once
        assert asyncio.run(worker_b.run_once()) is True
        assert port.reconcile_calls == 1

        # Stale worker-a completion with lease_token=1 is fenced off
        assert (
            outbox.complete(
                job_id=job.id,
                worker_id=f"{prefix}-WA",
                lease_token=1,
            )
            is False
        )
        final_job = outbox.get(job.id)
        assert final_job is not None
        assert final_job.state == "DONE"
        assert final_job.lease_token == 2
    finally:
        with db.transaction() as conn:
            conn.execute(text("DELETE FROM outbox_jobs WHERE id = :jid"), {"jid": f"{prefix}-JOB"})
            conn.execute(
                text("DELETE FROM remediation_actions WHERE incident_id = :iid"), {"iid": inc_id}
            )
            conn.execute(
                text("DELETE FROM remediation_plans WHERE incident_id = :iid"), {"iid": inc_id}
            )
            conn.execute(text("DELETE FROM incidents WHERE id = :iid"), {"iid": inc_id})
            conn.execute(
                text("DELETE FROM domain_events WHERE entity_id = :iid OR stream_id = :iid"),
                {"iid": inc_id},
            )
            conn.execute(
                text("DELETE FROM worker_heartbeats WHERE worker_id = :wid"),
                {"wid": f"{prefix}-WB"},
            )
            conn.execute(
                text(
                    "UPDATE audit_sequence_state "
                    "SET last_seq = COALESCE((SELECT MAX(audit_seq) FROM domain_events), 0) "
                    "WHERE singleton_id = 1"
                )
            )


def test_chaos_telemetry_collector_outage_degrades_gracefully(db: PostgresDatabase) -> None:
    """Kill OTel/Prom/Loki/Tempo -> circuit breakers open, degraded=True, /alerts flags."""

    def _fail_transport(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("telemetry backend unreachable", request=request)

    now = datetime.now(UTC)
    start = now - timedelta(minutes=5)

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_fail_transport)) as client:
            prom = PrometheusMetricsAdapter(
                breaker=CircuitBreaker(failure_threshold=1), client=client
            )
            loki = LokiLogAdapter(breaker=CircuitBreaker(failure_threshold=1), client=client)
            tempo = TempoTraceAdapter(breaker=CircuitBreaker(failure_threshold=1), client=client)

            m_batch = await prom.query("payments-api", start, now)
            l_batch = await loki.query("payments-api", start, now)
            t_batch = await tempo.query("payments-api", start, now)
            assert m_batch.degraded is True and len(m_batch.gaps) >= 1
            assert l_batch.degraded is True and len(l_batch.gaps) >= 1
            assert t_batch.degraded is True and len(t_batch.gaps) >= 1

    asyncio.run(_run())

    app = create_app(db=db)
    reg: SelfObservabilityRegistry = app.state.observability
    reg.set_degraded("otel_collector", "OTel Collector unreachable")
    with TestClient(app) as client:
        tok = client.post("/auth/switch-role", json={"role": Role.VIEWER.value}).json()["token"]
        alerts = client.get("/alerts", headers={"Authorization": f"Bearer {tok}"}).json()
        assert "otel_collector" in alerts["degraded_modes"]


def test_chaos_llm_outage_mid_incident_falls_back_to_rules() -> None:
    """Kill Gemini LLM mid-incident -> circuit breaker opens & falls back to rules."""

    async def _failing_gemini(_prompt: str) -> tuple[str, int]:
        raise TimeoutError("Gemini API timeout")

    adapter = GeminiReasoningAdapter(
        api_key="synthetic-key",
        circuit_breaker_failures=1,
        fallback=RulesReasoningAdapter(),
        call_fn=_failing_gemini,
    )
    proposal = asyncio.run(
        adapter.step(
            {
                "incident_id": "INC-CHAOS-LLM",
                "service": "ledger-service",
                "response_flags": ["UC"],
                "metrics": [{"id": "MET-1", "service": "ledger-service"}],
                "logs": [{"id": "LOG-1", "service": "ledger-service", "message": "upstream reset"}],
                "spans": [
                    {
                        "id": "SPN-1",
                        "service": "ledger-service",
                        "response_flags": "UC",
                        "status_code": 503,
                    }
                ],
                "revisions": [
                    {
                        "revision_id": "CFG-014",
                        "object_kind": "DestinationRule",
                        "object_name": "ledger-service",
                        "field_path": "trafficPolicy.connectionPool.tcp.maxConnections",
                        "previous_value": "200",
                        "current_value": "20",
                        "author": "dev-alice",
                    }
                ],
            },
            allowed_tools=("prometheus_query",),
            remaining_budget={"steps": 4, "tokens": 2000},
        )
    )
    assert proposal.degraded is True
    assert "gemini_error:TimeoutError" in proposal.narrative
    assert proposal.trajectory_steps[0].model_version == "rules-v1"

"""Integration tests for PostgreSQL schema, AuditStore, repositories, outbox, and crypto."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.adapters.storage.audit_store import ConflictError, PostgresAuditStore
from app.adapters.storage.crypto import CryptoError, EncryptedBlob, FieldEncryptor
from app.adapters.storage.outbox import OutboxRepository
from app.adapters.storage.postgres import PostgresDatabase
from app.adapters.storage.repositories import (
    IncidentRepository,
    ServiceRepository,
    SloRepository,
)
from app.adapters.storage.seed import seed_database
from app.core.domain.enums import (
    AutonomyLevel,
    DecisionState,
    HistoryEventType,
    IdempotencyClass,
    IncidentStatus,
    LadderLevel,
    Reversibility,
    Role,
    Severity,
)
from app.core.domain.incident_models import Incident, RemediationAction, RemediationPlan
from app.core.events.types import DomainEvent
from sqlalchemy import text


@pytest.fixture(scope="module")
def db() -> PostgresDatabase:
    database = PostgresDatabase(prefer_pooled=False)
    seed_database(database)
    yield database
    database.dispose()


def _cleanup_test_data(db: PostgresDatabase, prefix: str) -> None:
    like_pat = f"{prefix}%"
    with db.transaction() as conn:
        conn.execute(
            text("DELETE FROM outbox_jobs WHERE id LIKE :p OR dispatch_key LIKE :p"),
            {"p": like_pat},
        )
        conn.execute(
            text("DELETE FROM restricted_payloads WHERE id LIKE :p OR entity_id LIKE :p"),
            {"p": like_pat},
        )
        conn.execute(
            text("DELETE FROM approvals WHERE id LIKE :p OR plan_id LIKE :p"),
            {"p": like_pat},
        )
        conn.execute(
            text(
                "DELETE FROM remediation_actions "
                "WHERE id LIKE :p OR plan_id LIKE :p OR incident_id LIKE :p"
            ),
            {"p": like_pat},
        )
        conn.execute(
            text("DELETE FROM remediation_plans WHERE id LIKE :p OR incident_id LIKE :p"),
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
            text("DELETE FROM domain_events WHERE id LIKE :p OR stream_id LIKE :p"),
            {"p": like_pat},
        )
        conn.execute(
            text(
                "UPDATE audit_sequence_state "
                "SET last_seq = COALESCE((SELECT MAX(audit_seq) FROM domain_events), 0) "
                "WHERE singleton_id = 1"
            )
        )


def test_migrations_and_idempotent_seeding(db: PostgresDatabase) -> None:
    assert db.ping() is True
    assert asyncio.run(db.async_ping()) is True

    first = seed_database(db)
    second = seed_database(db)
    assert first == second
    assert first["services"] == 8
    assert first["demo_actors"] == 6
    assert first["slo_configs"] == 5

    svc_repo = ServiceRepository(db)
    services = svc_repo.list_services()
    assert len(services) >= 8
    payments = next(s for s in services if s.id == "payments-api")
    assert "ledger-service" in payments.dependencies

    actors = svc_repo.list_demo_actors()
    assert {a.role for a in actors} == {
        Role.SRE,
        Role.PLATFORM_ENGINEER,
        Role.SERVICE_OWNER,
        Role.ENGINEERING_MANAGER,
        Role.VIEWER,
        Role.SECURITY_REVIEWER,
    }


def test_concurrent_append_event_and_rollback_gap_free(db: PostgresDatabase) -> None:
    prefix = f"B02EVT-{uuid.uuid4().hex[:8]}"
    audit_store = PostgresAuditStore(db)
    now = datetime.now(UTC)

    try:
        baseline = db.execute_scalar(
            "SELECT last_seq FROM audit_sequence_state WHERE singleton_id=1"
        )
        base_seq = int(baseline or 0)

        def _worker(idx: int) -> int:
            ev = DomainEvent(
                event_id=f"{prefix}-E-{idx:02d}",
                stream_id=f"{prefix}-STR-{idx:02d}",
                sequence=1,
                entity_id=f"{prefix}-ENT",
                event_type=HistoryEventType.INCIDENT_DETECTED,
                stage="detect",
                actor="sre-demo",
                role=Role.SRE,
                timestamp=now,
                note=f"Concurrent event {idx}",
                after_value={"idx": idx},
                evidence_ids=("MET-001",),
            )
            return audit_store.append_event(ev, expected_version=0)

        with ThreadPoolExecutor(max_workers=4) as pool:
            assigned = list(pool.map(_worker, range(8)))

        assigned_sorted = sorted(assigned)
        assert assigned_sorted == list(range(base_seq + 1, base_seq + 9))

        # Rolled-back transaction must NOT leave an audit_seq gap
        with pytest.raises(RuntimeError, match="forced rollback"), db.transaction() as conn:
            rb_ev = DomainEvent(
                event_id=f"{prefix}-ROLLBACK",
                stream_id=f"{prefix}-STR-RB",
                sequence=1,
                entity_id=f"{prefix}-ENT",
                event_type=HistoryEventType.INDICATOR_COMPUTED,
                stage="measure",
                actor="sre-demo",
                role=Role.SRE,
                timestamp=now,
                note="Should roll back",
            )
            audit_store.append_in_tx(conn, (rb_ev,), expected_version=0)
            raise RuntimeError("forced rollback")

        after_rb_ev = DomainEvent(
            event_id=f"{prefix}-AFTER-RB",
            stream_id=f"{prefix}-STR-AFTER-RB",
            sequence=1,
            entity_id=f"{prefix}-ENT",
            event_type=HistoryEventType.INDICATOR_COMPUTED,
            stage="measure",
            actor="sre-demo",
            role=Role.SRE,
            timestamp=now,
            note="Committed after rollback",
        )
        next_seq = audit_store.append_event(after_rb_ev, expected_version=0)
        assert next_seq == base_seq + 9

        history = audit_store.get_history(f"{prefix}-ENT")
        assert [item.audit_seq for item in history] == list(range(base_seq + 1, base_seq + 10))

        cursor_events = audit_store.get_events_after(base_seq, limit=20)
        assert [item.audit_seq for item in cursor_events] == list(
            range(base_seq + 1, base_seq + 10)
        )

        # Async AuditStore port test + expected_version conflict
        port_ev = DomainEvent(
            event_id=f"{prefix}-PORT",
            stream_id=f"{prefix}-STR-AFTER-RB",
            sequence=2,
            entity_id=f"{prefix}-ENT",
            event_type=HistoryEventType.CAUSE_ATTRIBUTED,
            stage="attribute",
            actor="sre-demo",
            role=Role.SRE,
            timestamp=now,
            note="Port append",
        )
        asyncio.run(audit_store.append((port_ev,), expected_version=1))
        stream_events = asyncio.run(audit_store.read_stream(f"{prefix}-STR-AFTER-RB"))
        assert len(stream_events) == 2

        with pytest.raises(ConflictError):
            audit_store.append_event(
                DomainEvent(
                    event_id=f"{prefix}-STALE",
                    stream_id=f"{prefix}-STR-AFTER-RB",
                    sequence=3,
                    entity_id=f"{prefix}-ENT",
                    event_type=HistoryEventType.PLAN_PROPOSED,
                    stage="decide",
                    actor="sre-demo",
                    role=Role.SRE,
                    timestamp=now,
                    note="Stale version",
                ),
                expected_version=1,
            )
    finally:
        _cleanup_test_data(db, prefix)


def test_incident_optimistic_lock_and_slo_history(db: PostgresDatabase) -> None:
    prefix = f"B02INC-{uuid.uuid4().hex[:8]}"
    audit_store = PostgresAuditStore(db)
    repo = IncidentRepository(db, audit_store=audit_store)
    slo_repo = SloRepository(db)
    now = datetime.now(UTC)

    try:
        with db.transaction() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO fixture_runs (
                        run_id, scenario_code, adapter_mode, window_start, window_end, source_digest
                    )
                    VALUES (:run_id, 'A', 'fixture', :ws, :we, 'sha256-test')
                    """
                ),
                {"run_id": f"{prefix}-RUN", "ws": now - timedelta(minutes=10), "we": now},
            )

        inc = Incident(
            id=f"{prefix}-INC-1",
            service="ledger-service",
            summary="Synthetic pool overflow",
            severity=Severity.SEV_1,
            severity_reason="Tier 1 burn",
            status=IncidentStatus.DETECTED,
            decision_state=DecisionState.UNCONFIRMED,
            autonomy_level=AutonomyLevel.L1,
            error_budget_consumed=Decimal("0.012500"),
            error_budget_remaining=Decimal("0.987500"),
            version=1,
            created_at=now,
            updated_at=now,
        )
        created = repo.create_incident(
            inc,
            source_incident_id="INC-001",
            run_id=f"{prefix}-RUN",
        )
        assert created.version == 1

        by_src = repo.get_by_source_id(f"{prefix}-RUN", "INC-001")
        assert by_src is not None
        assert by_src.id == inc.id

        updated = repo.update_incident_cas(
            incident_id=inc.id,
            expected_version=1,
            status=IncidentStatus.ATTRIBUTING,
        )
        assert updated.version == 2
        assert updated.status == IncidentStatus.ATTRIBUTING

        with pytest.raises(ConflictError):
            repo.update_incident_cas(
                incident_id=inc.id,
                expected_version=1,
                status=IncidentStatus.ATTRIBUTED,
            )

        # SLO history preservation check (update to v2, verify v1 preserved, restore)
        fx_slo = slo_repo.get_by_service("fx-rates-service")
        assert fx_slo is not None
        orig_version = fx_slo.version
        new_cfg = type(fx_slo)(
            id=fx_slo.id,
            service=fx_slo.service,
            objective=Decimal("0.995000"),
            window_days=fx_slo.window_days,
            budgeting_strategy=fx_slo.budgeting_strategy,
            burn_tiers=fx_slo.burn_tiers,
            exclusions=fx_slo.exclusions,
            latency_target_ms=450,
            low_traffic_min_requests=fx_slo.low_traffic_min_requests,
            version=orig_version,
        )
        v_next = slo_repo.update_slo(
            new_cfg,
            expected_version=orig_version,
            changed_by="platform-demo",
        )
        assert v_next.version == orig_version + 1

        with pytest.raises(ConflictError):
            slo_repo.update_slo(
                new_cfg,
                expected_version=orig_version,
                changed_by="platform-demo",
            )

        history = slo_repo.get_history(fx_slo.id)
        assert len(history) >= 2
        assert history[0]["config_version"] == 1
        assert history[-1]["config_version"] == v_next.version

        # Restore fx-rates-service back to seeded state if we bumped from 1 -> 2
        with db.transaction() as conn:
            conn.execute(
                text(
                    "DELETE FROM slo_config_history "
                    "WHERE slo_id = :slo_id AND config_version = :ver"
                ),
                {"slo_id": fx_slo.id, "ver": v_next.version},
            )
            conn.execute(
                text(
                    """
                    UPDATE slo_configs
                    SET objective = :obj, latency_target_ms = :lat, config_version = :ver
                    WHERE id = :slo_id
                    """
                ),
                {
                    "slo_id": fx_slo.id,
                    "obj": fx_slo.objective,
                    "lat": fx_slo.latency_target_ms,
                    "ver": orig_version,
                },
            )
    finally:
        _cleanup_test_data(db, prefix)


def test_action_idempotency_replay_and_conflict(db: PostgresDatabase) -> None:
    prefix = f"B02ACT-{uuid.uuid4().hex[:8]}"
    repo = IncidentRepository(db)
    now = datetime.now(UTC)

    try:
        inc = Incident(
            id=f"{prefix}-INC",
            service="ledger-service",
            summary="Synthetic action test",
            severity=Severity.SEV_2,
            severity_reason="Test",
            status=IncidentStatus.PLANNING,
            decision_state=DecisionState.CONFIRMED,
            autonomy_level=AutonomyLevel.L2,
            error_budget_consumed=Decimal("0.005000"),
            error_budget_remaining=Decimal("0.995000"),
            version=1,
            created_at=now,
            updated_at=now,
        )
        repo.create_incident(inc)

        plan = RemediationPlan(
            plan_id=f"{prefix}-PLAN",
            incident_id=inc.id,
            actions=(),
            requires_approval=True,
            status="APPROVED",
            created_at=now,
        )
        repo.save_plan(plan)

        action = RemediationAction(
            action_id=f"{prefix}-ACT-1",
            ladder_level=LadderLevel.ROLL_BACK,
            action="open_revert_pr",
            target="DestinationRule/ledger-service",
            args={"maxConnections": 100},
            idempotency_class=IdempotencyClass.NON_IDEMPOTENT,
            reversibility=Reversibility.REVERSIBLE,
            blast_radius_services=("ledger-service", "payments-api"),
            precondition_version=14,
            idempotency_key=f"{prefix}-IDEM-KEY",
        )
        res1 = repo.reserve_or_replay_action(
            action_id=action.action_id,
            plan_id=plan.plan_id,
            incident_id=inc.id,
            action=action,
            requires_approval=True,
        )
        assert res1.replayed is False
        assert res1.execution_state == "PROPOSED"

        repo.mark_action_outcome(
            action_id=action.action_id,
            execution_state="EXECUTED",
            outcome_payload={"pr_number": 42, "status": "merged"},
            external_op_ref="pr-42",
        )

        # Replay identical args -> returns saved outcome without re-executing
        res_replay = repo.reserve_or_replay_action(
            action_id=f"{prefix}-ACT-2",
            plan_id=plan.plan_id,
            incident_id=inc.id,
            action=action,
            requires_approval=True,
        )
        assert res_replay.replayed is True
        assert res_replay.action_id == action.action_id
        assert res_replay.outcome_payload == {"pr_number": 42, "status": "merged"}

        # Replay same idempotency_key with changed args -> ConflictError
        mutated = RemediationAction(
            action_id=f"{prefix}-ACT-3",
            ladder_level=LadderLevel.ROLL_BACK,
            action="open_revert_pr",
            target="DestinationRule/ledger-service",
            args={"maxConnections": 50},
            idempotency_class=IdempotencyClass.NON_IDEMPOTENT,
            reversibility=Reversibility.REVERSIBLE,
            blast_radius_services=("ledger-service",),
            idempotency_key=f"{prefix}-IDEM-KEY",
        )
        with pytest.raises(ConflictError):
            repo.reserve_or_replay_action(
                action_id=mutated.action_id,
                plan_id=plan.plan_id,
                incident_id=inc.id,
                action=mutated,
                requires_approval=True,
            )
    finally:
        _cleanup_test_data(db, prefix)


def test_outbox_lease_fencing_and_dead_letter(db: PostgresDatabase) -> None:
    prefix = f"B02JOB-{uuid.uuid4().hex[:8]}"
    audit_store = PostgresAuditStore(db)
    outbox = OutboxRepository(db)
    now = datetime.now(UTC)

    try:
        ev = DomainEvent(
            event_id=f"{prefix}-EVT",
            stream_id=f"{prefix}-STR",
            sequence=1,
            entity_id=f"{prefix}-INC",
            event_type=HistoryEventType.PLAN_PROPOSED,
            stage="decide",
            actor="sre-demo",
            role=Role.SRE,
            timestamp=now,
            note="Outbox test event",
        )
        audit_store.append_event(ev)

        job = outbox.enqueue(
            job_id=f"{prefix}-J1",
            dispatch_key=f"{prefix}-DK1",
            job_type="execute_action",
            event_id=ev.event_id,
            payload={"action_id": "ACT-1"},
            available_at=now - timedelta(seconds=1),
        )
        assert job.state == "PENDING"
        assert job.lease_token == 0

        leased_a = outbox.lease_next(worker_id="worker-a", lease_seconds=5, now=now)
        assert leased_a is not None
        assert leased_a.id == job.id
        assert leased_a.lease_token == 1

        # Simulate lease expiration -> worker-b reclaims with lease_token=2
        future = now + timedelta(seconds=10)
        leased_b = outbox.lease_next(worker_id="worker-b", lease_seconds=30, now=future)
        assert leased_b is not None
        assert leased_b.id == job.id
        assert leased_b.lease_token == 2
        assert leased_b.lease_owner == "worker-b"

        # Stale worker-a with lease_token=1 is fenced off
        assert (
            outbox.heartbeat(
                job_id=job.id,
                worker_id="worker-a",
                lease_token=1,
                now=future + timedelta(seconds=1),
            )
            is False
        )
        assert (
            outbox.complete(
                job_id=job.id,
                worker_id="worker-a",
                lease_token=1,
                now=future + timedelta(seconds=1),
            )
            is False
        )

        # Worker-b completes cleanly
        assert (
            outbox.complete(
                job_id=job.id,
                worker_id="worker-b",
                lease_token=2,
                now=future + timedelta(seconds=2),
            )
            is True
        )
        done_job = outbox.get(job.id)
        assert done_job is not None
        assert done_job.state == "DONE"
        assert done_job.lease_owner is None
        assert done_job.lease_expires_at is None

        # Second job hitting max_attempts=1 transitions to terminal FAILED
        job2 = outbox.enqueue(
            job_id=f"{prefix}-J2",
            dispatch_key=f"{prefix}-DK2",
            job_type="send_notification",
            event_id=ev.event_id,
            payload={"recipient": "sre-demo"},
            available_at=future,
        )
        leased_2 = outbox.lease_next(worker_id="worker-b", lease_seconds=30, now=future)
        assert leased_2 is not None
        assert leased_2.id == job2.id
        terminal = outbox.fail(
            job_id=job2.id,
            worker_id="worker-b",
            lease_token=leased_2.lease_token,
            error_detail="downstream timeout",
            max_attempts=1,
            now=future,
        )
        assert terminal == "FAILED"
        failed_job = outbox.get(job2.id)
        assert failed_job is not None
        assert failed_job.state == "FAILED"
        assert failed_job.lease_owner is None
    finally:
        _cleanup_test_data(db, prefix)


def test_restricted_payloads_aes256_gcm_roundtrip_and_tamper(db: PostgresDatabase) -> None:
    prefix = f"B02SEC-{uuid.uuid4().hex[:8]}"
    key_primary = os.urandom(32)
    key_wrong = os.urandom(32)
    encryptor = FieldEncryptor(key_bytes=key_primary, key_id="test-key-v1")
    wrong_encryptor = FieldEncryptor(key_bytes=key_wrong, key_id="test-key-v1")
    repo = IncidentRepository(db, encryptor=encryptor)
    secret_text = json.dumps({"customer_note": "synthetic-restricted-token-999"})

    try:
        blob = repo.save_restricted_payload(
            payload_id=f"{prefix}-RP-1",
            entity_type="log_line",
            entity_id=f"{prefix}-LOG-1",
            field_name="raw_payload",
            plaintext=secret_text,
            schema_version=1,
        )
        assert len(blob.nonce) == 12
        assert b"synthetic-restricted-token-999" not in blob.ciphertext

        decrypted = repo.load_restricted_payload(
            entity_type="log_line",
            entity_id=f"{prefix}-LOG-1",
            field_name="raw_payload",
            schema_version=1,
        )
        assert decrypted == secret_text

        # Wrong AAD (field_name altered) must fail closed
        with pytest.raises(CryptoError):
            encryptor.decrypt(
                blob,
                entity_type="log_line",
                entity_id=f"{prefix}-LOG-1",
                field_name="different_field",
                schema_version=1,
            )

        # Wrong key must fail closed
        with pytest.raises(CryptoError):
            wrong_encryptor.decrypt(
                blob,
                entity_type="log_line",
                entity_id=f"{prefix}-LOG-1",
                field_name="raw_payload",
                schema_version=1,
            )

        # Tampered ciphertext must fail closed
        tampered = EncryptedBlob(
            ciphertext=bytes([blob.ciphertext[0] ^ 0xFF]) + blob.ciphertext[1:],
            nonce=blob.nonce,
            key_id=blob.key_id,
        )
        with pytest.raises(CryptoError):
            encryptor.decrypt(
                tampered,
                entity_type="log_line",
                entity_id=f"{prefix}-LOG-1",
                field_name="raw_payload",
                schema_version=1,
            )
    finally:
        _cleanup_test_data(db, prefix)

"""EXT-006 (E05-C): AuditAnchor canonical salted batching, tamper mismatch, and outage."""

from __future__ import annotations

import os
from dataclasses import replace

from app.adapters.storage.crypto import FieldEncryptor
from app.api.auth import issue_token
from app.api.main import create_app
from app.core.domain.enums import Role
from extensions.ledger.anchor_client import InMemoryLedgerContract, LedgerAnchorService
from extensions.ledger.canonical import AuditEventInput
from fastapi.testclient import TestClient


def _sample_events(start: int, count: int) -> list[AuditEventInput]:
    return [
        AuditEventInput(
            event_id=f"EVT-{seq}",
            audit_seq=seq,
            entity_id="INC-101",
            event_type="incident_attributed",
            stage="attribute",
            actor_role="sre",
            timestamp="2026-12-04T20:00:00+06:00",
            note_digest=f"0x{seq:064x}",
        )
        for seq in range(start, start + count)
    ]


def test_e05c_audit_anchor_happy_path_tamper_and_outage() -> None:
    contract = InMemoryLedgerContract()
    svc = LedgerAnchorService(
        backend=contract,
        encryptor=FieldEncryptor(key_bytes=os.urandom(32), key_id="e05-chain-v1"),
    )

    ev1 = _sample_events(1, 3)
    b1 = svc.create_audit_batch(batch_id="BATCH-1", events=ev1)
    svc.anchor_batch("BATCH-1")
    assert b1.status == "ANCHORED"
    assert b1.tx_hash is not None
    assert b1.block_number is not None

    ev2 = _sample_events(4, 2)
    b2 = svc.create_audit_batch(batch_id="BATCH-2", events=ev2, previous_batch=b1)
    assert b2.previous_batch_digest == b1.batch_digest
    svc.anchor_batch("BATCH-2")

    # Happy verification
    res_ok = svc.verify_audit_batch("BATCH-1", source_events=ev1)
    assert res_ok.verification_status == "MATCH"

    # Tampered event -> MISMATCH
    tampered_ev1 = [ev1[0], replace(ev1[1], actor_role="viewer"), ev1[2]]
    res_tampered = svc.verify_audit_batch("BATCH-1", source_events=tampered_ev1)
    assert res_tampered.verification_status == "MISMATCH"

    # Missing event -> MISMATCH
    res_missing = svc.verify_audit_batch("BATCH-1", source_events=ev1[:2])
    assert res_missing.verification_status == "MISMATCH"

    # Chain outage never blocks batch creation, leaves FAILED/UNAVAILABLE cleanly
    contract.outage = True
    ev3 = _sample_events(6, 2)
    b3 = svc.create_audit_batch(batch_id="BATCH-3", events=ev3, previous_batch=b2)
    svc.anchor_batch("BATCH-3")
    assert b3.status == "FAILED"

    res_unavail = svc.verify_audit_batch("BATCH-1", source_events=ev1)
    assert res_unavail.verification_status == "UNAVAILABLE"


def test_e05c_audit_anchor_http_endpoints() -> None:
    app = create_app()
    contract = InMemoryLedgerContract()
    svc = LedgerAnchorService(
        backend=contract,
        encryptor=FieldEncryptor(key_bytes=os.urandom(32), key_id="e05-http-v1"),
    )
    ev = _sample_events(1, 2)
    svc.create_audit_batch(batch_id="BATCH-HTTP-1", events=ev)
    svc.anchor_batch("BATCH-HTTP-1")
    app.state.ledger_service = svc
    app.state.ledger_source_events = {"BATCH-HTTP-1": ev}

    client = TestClient(app)
    viewer_token = issue_token(Role.VIEWER)
    sec_token = issue_token(Role.SECURITY_REVIEWER)

    r_get = client.get(
        "/audit/anchors/BATCH-HTTP-1",
        headers={"Authorization": f"Bearer {viewer_token}"},
    )
    assert r_get.status_code == 200
    assert r_get.json()["status"] == "ANCHORED"
    assert "salt_cipher" not in r_get.json()

    r_verify_forbidden = client.post(
        "/audit/anchors/BATCH-HTTP-1/verify",
        headers={"Authorization": f"Bearer {viewer_token}"},
    )
    assert r_verify_forbidden.status_code == 403

    r_verify_ok = client.post(
        "/audit/anchors/BATCH-HTTP-1/verify",
        headers={"Authorization": f"Bearer {sec_token}"},
    )
    assert r_verify_ok.status_code == 200
    assert r_verify_ok.json()["verification_status"] == "MATCH"

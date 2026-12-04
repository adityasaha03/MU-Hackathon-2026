"""EXT-007 (E05-D): ApprovalReceipt (kinds 1..5) and ModelRegistry anchoring & verification."""

from __future__ import annotations

import os

import pytest
from app.adapters.storage.crypto import FieldEncryptor
from app.api.auth import issue_token
from app.api.main import create_app
from app.core.domain.enums import Role
from extensions.ledger.anchor_client import InMemoryLedgerContract, LedgerAnchorService
from fastapi.testclient import TestClient


def test_e05d_approval_receipts_and_model_registry() -> None:
    contract = InMemoryLedgerContract()
    svc = LedgerAnchorService(
        backend=contract,
        encryptor=FieldEncryptor(key_bytes=os.urandom(32), key_id="e05-d-v1"),
    )

    # Kind 1..4 human decisions
    r1 = svc.create_approval_receipt(
        receipt_id="RCP-1",
        decision_event_id="EVT-10",
        approval_id="APR-10",
        kind_code=1,
        actor_role="platform_engineer",
        decision_scope="PLAN-1",
        target_digest="0x" + "a" * 64,
    )
    svc.anchor_approval_receipt("RCP-1")
    assert r1.status == "ANCHORED"
    assert svc.verify_approval_receipt("RCP-1").verification_status == "MATCH"

    # ModelRegistry requires an ANCHORED kind=5 promotion receipt
    with pytest.raises(ValueError):
        svc.register_model(
            model_id="MOD-RL-1",
            model_version_id="MV-1",
            family_code=2,
            version=1,
            artifact_digest="0x" + "b" * 64,
            metrics_digest="0x" + "c" * 64,
            promotion_receipt_id="RCP-1",
        )

    # Kind 5 model promotion receipt
    r5 = svc.create_approval_receipt(
        receipt_id="RCP-PROMO-1",
        decision_event_id="EVT-11",
        approval_id=None,
        kind_code=5,
        actor_role="engineering_manager",
        decision_scope="MOD-RL-1",
        target_digest="0x" + "b" * 64,
    )
    svc.anchor_approval_receipt("RCP-PROMO-1")
    assert r5.status == "ANCHORED"

    entry = svc.register_model(
        model_id="MOD-RL-1",
        model_version_id="MV-1",
        family_code=2,
        version=1,
        artifact_digest="0x" + "b" * 64,
        metrics_digest="0x" + "c" * 64,
        promotion_receipt_id="RCP-PROMO-1",
    )
    svc.anchor_model_registration("MOD-RL-1")
    assert entry.status == "ANCHORED"

    assert (
        svc.verify_model_registration(
            "MOD-RL-1", local_artifact_digest="0x" + "b" * 64
        ).verification_status
        == "MATCH"
    )
    assert (
        svc.verify_model_registration(
            "MOD-RL-1", local_artifact_digest="0x" + "f" * 64
        ).verification_status
        == "MISMATCH"
    )

    # Verify HTTP routes
    app = create_app()
    app.state.ledger_service = svc
    client = TestClient(app)
    sec_token = issue_token(Role.SECURITY_REVIEWER)

    assert (
        client.get(
            "/audit/receipts/RCP-PROMO-1",
            headers={"Authorization": f"Bearer {sec_token}"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/audit/receipts/RCP-PROMO-1/verify",
            headers={"Authorization": f"Bearer {sec_token}"},
        ).json()["verification_status"]
        == "MATCH"
    )
    assert (
        client.get(
            "/learning/models/MOD-RL-1/registry",
            headers={"Authorization": f"Bearer {sec_token}"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/learning/models/MOD-RL-1/verify",
            headers={"Authorization": f"Bearer {sec_token}"},
        ).json()["verification_status"]
        == "MATCH"
    )

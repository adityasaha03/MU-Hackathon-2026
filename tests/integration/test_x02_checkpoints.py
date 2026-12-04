"""X02 integration tests for E02 encrypted checkpoints and progressive remediation."""

from __future__ import annotations

import os

import pytest
from app.adapters.storage.crypto import FieldEncryptor
from extensions.checkpoints import CheckpointManager, ConcurrentEditRefusedError


def test_x02_encrypted_checkpoint_progressive_rollout_and_reverse_compensation() -> None:
    """E02 encrypts snapshot, advances 5% -> 25% -> 100%, refuses concurrent edits, compensates."""
    encryptor = FieldEncryptor(key_bytes=os.urandom(32), key_id="test-e02-v1")
    mgr = CheckpointManager(encryptor)

    rec = mgr.create_checkpoint(
        checkpoint_id="CHK-001",
        action_id="ACT-001",
        target_id="DestinationRule/ledger-service",
        previous_revision="rev-100",
        expected_after_revision="rev-101",
        before_snapshot={"maxConnections": 20},
        diff_payload={"maxConnections": 200},
    )
    assert len(rec.encrypted_before.nonce) == 12
    assert mgr.decrypt_before_snapshot("CHK-001") == {"maxConnections": 20}

    s1 = mgr.advance_step(
        checkpoint_id="CHK-001",
        current_target_revision="rev-100",
        args_digest="sha256-step1",
    )
    assert s1.scope == "5%"

    s2 = mgr.advance_step(
        checkpoint_id="CHK-001",
        current_target_revision="rev-101",
        args_digest="sha256-step2",
    )
    assert s2.scope == "25%"

    # Concurrent edit refusal
    with pytest.raises(ConcurrentEditRefusedError):
        mgr.advance_step(
            checkpoint_id="CHK-001",
            current_target_revision="rev-999-concurrent",
            args_digest="sha256-step3",
        )

    # Reverse-order compensation on regression
    comp = mgr.compensate_reverse("CHK-001")
    assert [c.scope for c in comp] == ["25%", "5%"]
    assert all(c.status == "COMPENSATED" for c in comp)

"""EXT-008 (T04): Combined X01-X07 P1 extension integration suite."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import yaml
from app.adapters.storage.crypto import FieldEncryptor
from app.core.domain.enums import LadderLevel
from extensions.checkpoints.manager import CheckpointManager
from extensions.federation.fedavg import (
    TEAM_CLIENTS,
    LocalClientDataset,
    run_federated_round,
    train_local_client,
)
from extensions.learning.q_learner import TabularQLearner
from extensions.ledger.anchor_client import InMemoryLedgerContract, LedgerAnchorService
from extensions.ledger.canonical import AuditEventInput, sha256_hex
from extensions.twin.simulator import TwinParams, evaluate_ai_parameter_synthesis, simulate_plan


def test_x01_through_x05_individual_smoke(tmp_path: Path) -> None:
    """X01-X05: Each P1 extension E01-E05 operates independently."""
    # X01: Digital Twin
    baseline = TwinParams(max_connections=20, arrival_rps=45.0)
    candidate = TwinParams(max_connections=200, arrival_rps=45.0)
    report = simulate_plan(baseline, candidate, seed=42, duration_sec=8.0)
    assert report.simulated is True
    assert report.risk_result == "PASS"

    synth = evaluate_ai_parameter_synthesis(
        twin_enabled=True,
        ai_parameter_synthesis=True,
        proposed_knob="maxConnections",
        proposed_value=200.0,
        baseline=baseline,
    )
    assert synth.requires_human_approval is True

    # X02: Checkpoints & progressive remediation
    enc = FieldEncryptor(key_bytes=os.urandom(32), key_id="x01-x05-v1")
    ckpt_mgr = CheckpointManager(encryptor=enc)
    ckpt = ckpt_mgr.create_checkpoint(
        checkpoint_id="CKPT-X02",
        action_id="ACT-X02",
        target_id="DestinationRule/ledger-service",
        previous_revision="rev-10",
        expected_after_revision="rev-11",
        before_snapshot={"maxConnections": 20},
        diff_payload={"maxConnections": 200},
    )
    step1 = ckpt_mgr.advance_step(
        checkpoint_id=ckpt.checkpoint_id,
        current_target_revision="rev-10",
        args_digest="digest-1",
    )
    assert step1.scope == "5%"
    step2 = ckpt_mgr.advance_step(
        checkpoint_id=ckpt.checkpoint_id,
        current_target_revision="rev-11",
        args_digest="digest-1",
    )
    assert step2.scope == "25%"
    step3 = ckpt_mgr.advance_step(
        checkpoint_id=ckpt.checkpoint_id,
        current_target_revision="rev-11",
        args_digest="digest-1",
    )
    assert step3.scope == "100%"

    # X03: Tabular Q-Learning RL
    rl = TabularQLearner()
    rl.update(
        state_key="DestinationRule|high_burn",
        action=LadderLevel.ROLL_BACK,
        reward=1.0,
        next_state_key="healthy",
    )
    ranked = rl.rank_actions(
        "DestinationRule|high_burn", [LadderLevel.ROLL_BACK, LadderLevel.CIRCUIT_BREAK]
    )
    assert ranked[0][0] == LadderLevel.ROLL_BACK
    frozen = rl.freeze_artifact(tmp_path / "rl_frozen.json", version=1)
    assert len(frozen.sha256) == 64

    # X04: 3-client FedAvg
    updates = [
        train_local_client(
            LocalClientDataset(
                client_id=cid,
                features=np.array([[0.1, 0.2], [0.9, 0.8], [0.85, 0.9], [0.15, 0.1]]),
                labels=np.array([0, 1, 1, 0]),
            ),
            classes=np.array([0, 1]),
        )
        for cid in TEAM_CLIENTS
    ]
    fl_res = run_federated_round(
        updates,
        holdout_features=np.array([[0.1, 0.1], [0.9, 0.9]]),
        holdout_labels=np.array([0, 1]),
        expected_coef_shape=(1, 2),
    )
    assert fl_res.accepted_clients == tuple(TEAM_CLIENTS)
    assert len(fl_res.artifact_sha256) == 64

    # X05: Ledger contracts + privacy
    ledger = LedgerAnchorService(backend=InMemoryLedgerContract(), encryptor=enc)
    ev = [
        AuditEventInput(
            event_id="EVT-X05-1",
            audit_seq=1,
            entity_id="INC-X05",
            event_type="incident_attributed",
            stage="attribute",
            actor_role="sre",
            timestamp="2026-12-04T21:00:00+06:00",
        )
    ]
    ledger.create_audit_batch(batch_id="BATCH-X05", events=ev)
    assert ledger.anchor_batch("BATCH-X05").status == "ANCHORED"
    assert ledger.verify_audit_batch("BATCH-X05", source_events=ev).verification_status == "MATCH"


def test_x06_combined_e01_to_e05_workflow(tmp_path: Path) -> None:
    """X06: End-to-end Scenario-A-like workflow integrating E01 -> E03 -> E04 -> E02 -> E05."""
    enc = FieldEncryptor(key_bytes=os.urandom(32), key_id="x06-v1")

    # 1. E03 + E04 produce frozen advisory artifacts
    rl = TabularQLearner()
    rl.update(
        state_key="DestinationRule|connection_exhaustion",
        action=LadderLevel.ROLL_BACK,
        reward=1.5,
        next_state_key="ok",
    )
    rl_artifact = rl.freeze_artifact(tmp_path / "rl_x06.json", version=1)

    # 2. E01 Twin simulates candidate rollback
    sim = simulate_plan(
        TwinParams(max_connections=20, arrival_rps=50.0),
        TwinParams(max_connections=200, arrival_rps=50.0),
        seed=7,
    )
    assert sim.risk_result == "PASS"

    # 3. E05 ApprovalReceipt (kind=1) + ModelRegistry (kind=5 promotion)
    ledger = LedgerAnchorService(backend=InMemoryLedgerContract(), encryptor=enc)
    ledger.create_approval_receipt(
        receipt_id="RCP-X06-APR",
        decision_event_id="EVT-X06-2",
        approval_id="APR-X06",
        kind_code=1,
        actor_role="platform_engineer",
        decision_scope="PLAN-X06",
        target_digest=sha256_hex("roll_back:DestinationRule/ledger-service"),
    )
    assert ledger.anchor_approval_receipt("RCP-X06-APR").status == "ANCHORED"

    ledger.create_approval_receipt(
        receipt_id="RCP-X06-PROMO",
        decision_event_id="EVT-X06-3",
        approval_id=None,
        kind_code=5,
        actor_role="engineering_manager",
        decision_scope="MOD-X06",
        target_digest="0x" + rl_artifact.sha256,
    )
    assert ledger.anchor_approval_receipt("RCP-X06-PROMO").status == "ANCHORED"

    ledger.register_model(
        model_id="MOD-X06",
        model_version_id="MV-X06",
        family_code=2,
        version=1,
        artifact_digest="0x" + rl_artifact.sha256,
        metrics_digest=sha256_hex("precision:1.0"),
        promotion_receipt_id="RCP-X06-PROMO",
    )
    assert ledger.anchor_model_registration("MOD-X06").status == "ANCHORED"

    # 4. E02 Progressive rollout 5% -> 25% -> 100%
    ckpt_mgr = CheckpointManager(encryptor=enc)
    ckpt = ckpt_mgr.create_checkpoint(
        checkpoint_id="CKPT-X06",
        action_id="ACT-X06",
        target_id="DestinationRule/ledger-service",
        previous_revision="git-rev-a41f9c2",
        expected_after_revision="git-rev-b52e0d3",
        before_snapshot={"maxConnections": 20},
        diff_payload={"maxConnections": 200},
    )
    for rev, expected_scope in (
        ("git-rev-a41f9c2", "5%"),
        ("git-rev-b52e0d3", "25%"),
        ("git-rev-b52e0d3", "100%"),
    ):
        step = ckpt_mgr.advance_step(
            checkpoint_id=ckpt.checkpoint_id,
            current_target_revision=rev,
            args_digest="digest-x06",
        )
        assert step.scope == expected_scope

    # 5. E05 AuditAnchor batch & verification
    events = [
        AuditEventInput(
            event_id=f"EVT-X06-{idx}",
            audit_seq=idx,
            entity_id="INC-X06",
            event_type="stage_completed",
            stage="verify",
            actor_role="platform_engineer",
            timestamp="2026-12-04T21:30:00+06:00",
        )
        for idx in range(1, 4)
    ]
    ledger.create_audit_batch(batch_id="BATCH-X06", events=events)
    assert ledger.anchor_batch("BATCH-X06").status == "ANCHORED"
    assert (
        ledger.verify_audit_batch("BATCH-X06", source_events=events).verification_status
        == "MATCH"
    )
    assert (
        ledger.verify_model_registration(
            "MOD-X06", local_artifact_digest="0x" + rl_artifact.sha256
        ).verification_status
        == "MATCH"
    )


def test_x07_extension_flags_default_off_and_privacy_on() -> None:
    """X07: All P1/P2 extension flags default to false while privacy boundary stays active."""
    cfg = yaml.safe_load(Path("config/extensions.yaml").read_text(encoding="utf-8"))
    exts = cfg["extensions"]
    assert exts["twin"]["enabled"] is False
    assert exts["twin"]["ai_parameter_synthesis"] is False
    assert exts["checkpoints"]["enabled"] is False
    assert exts["learning"]["enabled"] is False
    assert exts["federation"]["enabled"] is False
    assert exts["ledger"]["enabled"] is False

    assert cfg["privacy"]["sanitize_for_purpose"] is True
    assert cfg["privacy"]["field_encryption"] is True
    assert cfg["notifications"]["inapp"] is True
    assert cfg["notifications"]["telegram"] is False

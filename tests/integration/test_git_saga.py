"""Integration tests for bare-Git PR/CI/sync Saga remediation and compensations (B09)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from app.adapters.remediation.git_saga import (
    GitSagaRemediationAdapter,
    LocalGitSandbox,
)
from app.adapters.storage.audit_store import PostgresAuditStore
from app.adapters.storage.postgres import PostgresDatabase
from app.core.domain.enums import (
    HistoryEventType,
    IdempotencyClass,
    LadderLevel,
    Reversibility,
)
from app.core.domain.incident_models import RemediationAction
from sqlalchemy import text


@pytest.fixture(scope="module")
def db() -> Iterator[PostgresDatabase]:
    database = PostgresDatabase(prefer_pooled=False)
    yield database
    database.dispose()


def _cleanup_events(db: PostgresDatabase, prefix: str) -> None:
    like_pat = f"{prefix}%"
    with db.transaction() as conn:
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


def test_bare_git_revert_preserves_concurrent_human_edit_and_requires_reapproval(
    tmp_path: Path,
) -> None:
    sandbox = LocalGitSandbox(root_dir=tmp_path / "sandbox")
    manifest = "destinationrules/ledger-service.yaml"
    sandbox.commit_manifest(
        rel_path=manifest,
        content_dict={
            "kind": "DestinationRule",
            "metadata": {"name": "ledger-service"},
            "spec": {
                "trafficPolicy": {
                    "connectionPool": {"tcp": {"maxConnections": 20}},
                    "tls": {"mode": "SIMPLE"},
                }
            },
        },
        message="feat: restrict maxConnections to 20",
        author="dev-alice",
    )

    pr = sandbox.open_revert_pr(
        rel_path=manifest,
        field_path="spec.trafficPolicy.connectionPool.tcp.maxConnections",
        target_value=200,
        idempotency_key="revert-ledger-maxconn-1",
    )
    assert sandbox.run_ci(pr.pr_id, should_pass=True) is True

    # Concurrent human edit to an UNRELATED field in the same YAML manifest
    sandbox.commit_manifest(
        rel_path=manifest,
        content_dict={
            "kind": "DestinationRule",
            "metadata": {"name": "ledger-service"},
            "spec": {
                "trafficPolicy": {
                    "connectionPool": {"tcp": {"maxConnections": 20}},
                    "tls": {"mode": "MUTUAL"},
                }
            },
        },
        message="sec: enable MUTUAL tls on ledger-service",
        author="human-sec",
    )

    # Refreshing PR forces reapproval because base commit changed
    sandbox.refresh_pr_preserving_concurrent_edits(pr.pr_id)
    assert pr.reapproval_required is True
    with pytest.raises(RuntimeError, match="Reapproval required"):
        sandbox.merge_and_sync(pr.pr_id)

    sandbox.approve_pr(pr.pr_id)
    merged = sandbox.merge_and_sync(pr.pr_id, sync_succeeds=True)
    assert merged.status == "MERGED"
    assert merged.synced is True

    final_doc = sandbox.read_manifest(manifest, branch="main")
    tp = final_doc["spec"]["trafficPolicy"]
    assert tp["connectionPool"]["tcp"]["maxConnections"] == 200
    assert tp["tls"]["mode"] == "MUTUAL"


def test_git_saga_ci_and_sync_failures_trigger_reverse_compensations(
    tmp_path: Path,
    db: PostgresDatabase,
) -> None:
    prefix = f"B09SAGA-{uuid.uuid4().hex[:8]}"
    sandbox = LocalGitSandbox(root_dir=tmp_path / "saga")
    audit_store = PostgresAuditStore(db)
    adapter = GitSagaRemediationAdapter(sandbox, audit_store=audit_store)
    manifest = "destinationrules/ledger-service.yaml"

    sandbox.commit_manifest(
        rel_path=manifest,
        content_dict={
            "kind": "DestinationRule",
            "spec": {"trafficPolicy": {"connectionPool": {"tcp": {"maxConnections": 20}}}},
        },
        message="feat: bad maxConnections",
    )

    try:
        # 1. CI failure closes open PR via reverse compensation and records audit event
        ci_fail_action = RemediationAction(
            action_id=f"{prefix}-ACT-CI",
            ladder_level=LadderLevel.ROLL_BACK,
            action="open_revert_pr",
            target="DestinationRule/ledger-service",
            args={
                "incident_id": f"{prefix}-INC-CI",
                "path": manifest,
                "field_path": "spec.trafficPolicy.connectionPool.tcp.maxConnections",
                "previous_value": 200,
                "current_value": 20,
                "simulate_ci_fail": True,
            },
            idempotency_class=IdempotencyClass.NON_IDEMPOTENT,
            reversibility=Reversibility.REVERSIBLE,
            blast_radius_services=("ledger-service",),
            idempotency_key=f"{prefix}-KEY-CI",
        )
        ci_outcome = asyncio.run(adapter.execute(ci_fail_action))
        assert ci_outcome.succeeded is False
        assert ci_outcome.status == "COMPENSATED"
        assert ci_outcome.output is not None
        assert ci_outcome.output["pr_status"] == "CLOSED"
        assert "close_pr" in ci_outcome.output["compensations"]

        ci_history = audit_store.get_history(f"{prefix}-INC-CI")
        assert len(ci_history) == 1
        assert ci_history[0].event.event_type == HistoryEventType.ACTION_COMPENSATED

        # 2. Sync failure after merge opens compensating PR and records audit event
        sync_fail_action = RemediationAction(
            action_id=f"{prefix}-ACT-SYNC",
            ladder_level=LadderLevel.ROLL_BACK,
            action="open_revert_pr",
            target="DestinationRule/ledger-service",
            args={
                "incident_id": f"{prefix}-INC-SYNC",
                "path": manifest,
                "field_path": "spec.trafficPolicy.connectionPool.tcp.maxConnections",
                "previous_value": 200,
                "current_value": 20,
                "controller": "flux",
                "simulate_sync_fail": True,
            },
            idempotency_class=IdempotencyClass.NON_IDEMPOTENT,
            reversibility=Reversibility.REVERSIBLE,
            blast_radius_services=("ledger-service",),
            idempotency_key=f"{prefix}-KEY-SYNC",
        )
        sync_outcome = asyncio.run(adapter.execute(sync_fail_action))
        assert sync_outcome.succeeded is False
        assert sync_outcome.status == "COMPENSATED"
        assert sync_outcome.output is not None
        assert sync_outcome.output["compensating_pr_id"] is not None

        sync_history = audit_store.get_history(f"{prefix}-INC-SYNC")
        assert len(sync_history) == 1
        assert sync_history[0].event.event_type == HistoryEventType.ACTION_COMPENSATED
    finally:
        _cleanup_events(db, prefix)

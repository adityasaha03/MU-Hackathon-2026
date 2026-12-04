"""Contract tests for 4-source ChangeEventPort, GET /revisions, and POST attribution."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from app.adapters.changes.multi_source import MultiSourceChangeEventAdapter
from app.adapters.storage.postgres import PostgresDatabase
from app.adapters.storage.seed import seed_database
from app.api.main import create_app
from app.core.domain.enums import ChangeSource, Role
from app.core.domain.models import ConfigRevision
from fastapi.testclient import TestClient
from sqlalchemy import text


@pytest.fixture(scope="module")
def db() -> Iterator[PostgresDatabase]:
    database = PostgresDatabase(prefer_pooled=False)
    seed_database(database)
    yield database
    database.dispose()


def _cleanup_prefix(db: PostgresDatabase, prefix: str) -> None:
    like_pat = f"{prefix}%"
    with db.transaction() as conn:
        conn.execute(
            text("DELETE FROM attributions WHERE incident_id LIKE :p"),
            {"p": like_pat},
        )
        conn.execute(
            text("DELETE FROM incidents WHERE id LIKE :p"),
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


def test_revisions_always_reports_all_4_sources_even_when_unavailable(
    db: PostgresDatabase,
) -> None:
    now = datetime.now(UTC)
    git_rev = ConfigRevision(
        revision_id="CFG-014",
        source=ChangeSource.GIT,
        object_kind="DestinationRule",
        object_name="ledger-service",
        field_path="trafficPolicy.connectionPool.tcp.maxConnections",
        previous_value="200",
        current_value="20",
        author="dev-alice",
        merger="sre-bob",
        service_account="argocd-sync-bot",
        committed_at=now,
        effective_sync_at=now,
    )

    def _fail_flag() -> list[ConfigRevision]:
        raise ConnectionError("feature flag backend down")

    adapter = MultiSourceChangeEventAdapter(
        providers={
            ChangeSource.GIT: lambda: [git_rev],
            ChangeSource.GITOPS: lambda: [],
            ChangeSource.K8S_AUDIT: lambda: [],
            ChangeSource.FEATURE_FLAG: _fail_flag,
        }
    )

    batch = asyncio.run(adapter.list_changes())
    assert [s.value for s in batch.sources_searched] == [
        "git",
        "gitops",
        "k8s_audit",
        "feature_flag",
    ]
    assert len(batch.revisions) == 1
    assert batch.revisions[0].author == "dev-alice"
    assert batch.revisions[0].merger == "sre-bob"
    assert batch.revisions[0].service_account == "argocd-sync-bot"
    assert "feature_flag" in batch.unavailable_sources

    app = create_app(db=db)
    app.state.change_adapter = adapter
    with TestClient(app) as client:
        token = client.post("/auth/switch-role", json={"role": Role.VIEWER.value}).json()["token"]
        res = client.get("/revisions", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 200
        body = res.json()
        assert body["sources_searched"] == ["git", "gitops", "k8s_audit", "feature_flag"]
        assert body["revisions"][0]["revision_id"] == "CFG-014"
        assert "feature_flag" in body["unavailable_sources"]


def test_post_attribution_worked_body_and_decline_with_validation(
    db: PostgresDatabase,
    worked_attribution_payload: dict[str, object],
) -> None:
    prefix = f"B09ATTR-{uuid.uuid4().hex[:8]}"
    now = datetime.now(UTC)

    try:
        with db.transaction() as conn:
            for idx in (1, 2):
                conn.execute(
                    text(
                        """
                        INSERT INTO incidents (
                            id, service_id, summary, severity, severity_reason, status,
                            decision_state, autonomy_level, error_budget_consumed,
                            error_budget_remaining, version, created_at, updated_at
                        )
                        VALUES (
                            :id, 'ledger-service', 'Synthetic attribution test',
                            'SEV-1', 'Tier 1 burn', 'ATTRIBUTING', 'UNCONFIRMED', 'L1',
                            0.01, 0.99, 1, :now, :now
                        )
                        """
                    ),
                    {"id": f"{prefix}-{idx}", "now": now},
                )

        with TestClient(create_app(db=db)) as client:
            viewer_tok = client.post(
                "/auth/switch-role", json={"role": Role.VIEWER.value}
            ).json()["token"]
            sre_tok = client.post(
                "/auth/switch-role", json={"role": Role.SRE.value}
            ).json()["token"]

            assert (
                client.post(f"/incidents/{prefix}-1/attribution", json={}).status_code == 401
            )
            assert (
                client.post(
                    f"/incidents/{prefix}-1/attribution",
                    headers={"Authorization": f"Bearer {viewer_tok}"},
                    json={},
                ).status_code
                == 403
            )
            assert (
                client.post(
                    f"/incidents/{prefix}-1/attribution",
                    headers={"Authorization": f"Bearer {sre_tok}"},
                    json={"actor": "sre-demo"},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    "/incidents/INC-MISSING/attribution",
                    headers={"Authorization": f"Bearer {sre_tok}"},
                    json=worked_attribution_payload,
                ).status_code
                == 404
            )

            ok = client.post(
                f"/incidents/{prefix}-1/attribution",
                headers={"Authorization": f"Bearer {sre_tok}"},
                json=worked_attribution_payload,
            )
            assert ok.status_code == 200
            ok_body = ok.json()
            assert ok_body["status"] == "ATTRIBUTED"
            assert ok_body["decision_state"] == "CONFIRMED"
            assert ok_body["attribution"]["object_kind"] == "DestinationRule"

            # Re-attributing an already ATTRIBUTED incident must fail with 409
            conflict = client.post(
                f"/incidents/{prefix}-1/attribution",
                headers={"Authorization": f"Bearer {sre_tok}"},
                json=worked_attribution_payload,
            )
            assert conflict.status_code == 409

            # Decline moves incident to NEEDS_REVIEW and records cause_declined
            declined = client.post(
                f"/incidents/{prefix}-2/attribution",
                headers={"Authorization": f"Bearer {sre_tok}"},
                json={
                    "action": "decline",
                    "actor": "sre-demo",
                    "missing_evidence": ["trace_spans"],
                    "question": "Which revision touched ledger-service pool?",
                },
            )
            assert declined.status_code == 200
            dec_body = declined.json()
            assert dec_body["status"] == "NEEDS_REVIEW"
            assert dec_body["decision_state"] == "DECLINED"

            hist = client.get(
                f"/history/{prefix}-2",
                headers={"Authorization": f"Bearer {viewer_tok}"},
            )
            assert hist.status_code == 200
            assert hist.json()[-1]["event_type"] == "cause_declined"
    finally:
        _cleanup_prefix(db, prefix)

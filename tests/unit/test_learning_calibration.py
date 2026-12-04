"""Unit tests for R14 learning calibration, correction reuse, PIR, and learning routes."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from app.adapters.reasoning import RulesReasoningAdapter
from app.api.routes.learning import (
    InMemoryLearningStore,
    export_history_jsonl,
    get_learning_store,
    router,
)
from app.core.domain.enums import (
    AutonomyLevel,
    DecisionState,
    HistoryEventType,
    IncidentStatus,
    Role,
    Severity,
)
from app.core.domain.models import (
    Attribution,
    Incident,
    OperatorCorrection,
    VerificationRecord,
)
from app.core.events.types import DomainEvent
from app.core.stages.learning import (
    AttributionOutcome,
    build_post_incident_review,
    compute_calibration,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_calibration_metrics_explicit_denominators_and_zero_safe() -> None:
    """Calibration never divides by zero and returns explicit numerator/denominator."""
    empty_report = compute_calibration([])
    assert empty_report.sample_size == 0
    assert empty_report.attribution_precision.denominator == 0
    assert empty_report.attribution_precision.rate is None
    assert empty_report.correct_abstention_rate.denominator == 0
    assert empty_report.correct_abstention_rate.rate is None
    assert empty_report.evidence_path_validity.denominator == 0
    assert empty_report.evidence_path_validity.rate is None

    outcomes = [
        AttributionOutcome("INC-1", False, True, False, True),
        AttributionOutcome("INC-2", False, False, False, True),
        AttributionOutcome("INC-3", True, False, True, False),
    ]
    report = compute_calibration(outcomes)
    assert report.sample_size == 3
    assert report.attribution_precision.numerator == 1
    assert report.attribution_precision.denominator == 2
    assert report.attribution_precision.rate == Decimal("0.5000")
    assert report.correct_abstention_rate.numerator == 1
    assert report.correct_abstention_rate.denominator == 1
    assert report.correct_abstention_rate.rate == Decimal("1.0000")


def test_prior_correction_changes_subsequent_changed_id_incident() -> None:
    """Stored correction on INC-001 visibly changes attribution on new INC-999."""
    adapter = RulesReasoningAdapter()
    base_ctx = {
        "incident_id": "INC-999",
        "service": "payments-api",
        "target_service": "payments-api",
        "metric_ids": ["MET-1"],
        "metric_names": ["http_requests_total"],
        "log_ids": ["LOG-1"],
        "span_ids": ["SPN-1"],
        "response_flags": ["UC"],
        "revisions": [
            {
                "revision_id": "CFG-PAY",
                "object_kind": "DestinationRule",
                "object_name": "payments-api",
                "field": "trafficPolicy.connectionPool.tcp.maxConnections",
                "previous_value": "200",
                "current_value": "20",
                "commit_sha": "aaa111",
                "author": "dev-1",
                "committed_at": "2026-12-03T19:00:00+00:00",
            },
            {
                "revision_id": "CFG-LEDGER",
                "object_kind": "DestinationRule",
                "object_name": "ledger-service",
                "field": "trafficPolicy.connectionPool.tcp.maxConnections",
                "previous_value": "200",
                "current_value": "20",
                "commit_sha": "bbb222",
                "author": "dev-2",
                "committed_at": "2026-12-03T19:05:00+00:00",
            },
        ],
    }

    before = asyncio.run(adapter.step(base_ctx, ("propose_attribution",), {"steps": 5}))
    assert before.attribution is not None
    assert before.attribution.object_name == "payments-api"

    correction = OperatorCorrection(
        correction_id="COR-001",
        incident_id="INC-001",
        previous_object="DestinationRule/payments-api",
        corrected_object="DestinationRule/ledger-service",
        actor="sre-demo",
        rationale="Downstream ledger-service DestinationRule caused UC",
        recorded_at=datetime(2026, 12, 3, 19, 10, tzinfo=UTC),
    )
    after = asyncio.run(
        adapter.step(
            {**base_ctx, "operator_corrections": [correction]},
            ("propose_attribution",),
            {"steps": 5},
        )
    )
    assert after.attribution is not None
    assert after.attribution.object_name == "ledger-service"
    assert after.attribution.change_event == "bbb222"


def test_pir_derived_strictly_from_real_events_and_routes_work() -> None:
    """PIR contains only recorded event timestamps/actions; FastAPI routes respond cleanly."""
    t0 = datetime(2026, 12, 3, 14, 0, tzinfo=UTC)
    t1 = datetime(2026, 12, 3, 14, 5, tzinfo=UTC)
    inc = Incident(
        id="INC-100",
        service="payments-api",
        summary="503 UC on ledger-service",
        severity=Severity.SEV_1,
        severity_reason="Tier 1 burn crossed",
        status=IncidentStatus.RESOLVED,
        decision_state=DecisionState.CONFIRMED,
        autonomy_level=AutonomyLevel.L2,
        error_budget_consumed=Decimal("0.0164"),
        error_budget_remaining=Decimal("0.9836"),
        version=2,
        created_at=t0,
        updated_at=t1,
        attribution=Attribution(
            object_kind="DestinationRule",
            object_name="ledger-service",
            field="maxConnections",
            previous_value="200",
            current_value="20",
            change_event="a41f9c2",
            actor="sre-demo",
        ),
    )
    events = [
        DomainEvent(
            event_id="EVT-1",
            stream_id="INC-100",
            sequence=1,
            entity_id="INC-100",
            event_type=HistoryEventType.INCIDENT_DETECTED,
            stage="observe",
            actor="system",
            role=Role.SRE,
            timestamp=t0,
            note="Detected 503 UC spike",
        ),
        DomainEvent(
            event_id="EVT-2",
            stream_id="INC-100",
            sequence=2,
            entity_id="INC-100",
            event_type=HistoryEventType.ACTION_EXECUTED,
            stage="remediate",
            actor="platform-demo",
            role=Role.PLATFORM_ENGINEER,
            timestamp=t1,
            note="Merged revert PR #42",
        ),
    ]
    verifications = [
        VerificationRecord(
            verification_id="VER-1",
            incident_id="INC-100",
            cause_removed=True,
            symptom_resolved=True,
            hold_seconds=120,
            coverage_pct=Decimal("99.5"),
            before_sli=Decimal("0.858"),
            after_sli=Decimal("0.999"),
            metastable_storm_detected=False,
            verified_at=t1,
            actor="sre-demo",
        )
    ]

    pir = build_post_incident_review(inc, events, verifications, generated_at=t1)
    assert len(pir.timeline) == 2
    assert len(pir.actions_taken) == 1
    assert "Merged revert PR #42" in pir.actions_taken[0]
    assert "2026-12-03T20:00:00+06:00" in pir.timeline[0]

    jsonl = export_history_jsonl(events)
    assert len(jsonl.splitlines()) == 2

    store = InMemoryLearningStore()
    store.incidents["INC-100"] = inc
    store.events["INC-100"] = events
    store.verifications["INC-100"] = verifications
    store.outcomes.append(AttributionOutcome("INC-100", False, True, False, True))

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_learning_store] = lambda: store
    client = TestClient(app)

    cal_res = client.get("/learning/calibration")
    assert cal_res.status_code == 200
    assert cal_res.json()["attribution_precision"] == {"num": 1, "den": 1, "value": "1.0000"}

    pir_res = client.post("/incidents/INC-100/post-incident-review")
    assert pir_res.status_code == 200
    assert pir_res.json()["timeline_count"] == 2

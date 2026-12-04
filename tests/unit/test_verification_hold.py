"""Unit tests for R11 remediate_saga and R12 verification hold (Case M)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.domain.enums import IncidentStatus, LadderLevel
from app.core.stages.remediate_saga import (
    SagaStepName,
    SagaStepRecord,
    plan_reverse_compensations,
    predict_sync_regression,
)
from app.core.stages.verify import verify_recovery


def test_case_m_metastable_storm_proposes_load_shedding_without_loop() -> None:
    """Case M: cause_removed=True, symptom_resolved=False, retries high -> circuit_break."""
    outcome = verify_recovery(
        before_sli=Decimal("0.920"),
        after_sli=Decimal("0.950"),
        cause_removed=True,
        hold_seconds=150,
        coverage_pct=Decimal("0.99"),
        retry_amplification=Decimal("3.0"),
        replan_count=0,
    )
    assert outcome.cause_removed is True
    assert outcome.symptom_resolved is False
    assert outcome.metastable_storm_detected is True
    assert outcome.proposed_next_step == LadderLevel.CIRCUIT_BREAK
    assert outcome.next_status == IncidentStatus.PLANNING

    # Bounded replans -> escalate instead of infinite loop
    escalated = verify_recovery(
        before_sli=Decimal("0.920"),
        after_sli=Decimal("0.950"),
        cause_removed=True,
        hold_seconds=150,
        coverage_pct=Decimal("0.99"),
        retry_amplification=Decimal("3.0"),
        replan_count=2,
        max_replans=2,
    )
    assert escalated.next_status == IncidentStatus.ESCALATED
    assert escalated.proposed_next_step == LadderLevel.ESCALATE


def test_verified_recovery_requires_hold_and_coverage() -> None:
    """Short hold period keeps status in VERIFYING with symptom_resolved=False."""
    incomplete = verify_recovery(
        before_sli=Decimal("0.950"),
        after_sli=Decimal("0.9995"),
        cause_removed=True,
        hold_seconds=30,
        coverage_pct=Decimal("0.99"),
    )
    assert incomplete.symptom_resolved is False
    assert incomplete.next_status == IncidentStatus.VERIFYING

    complete = verify_recovery(
        before_sli=Decimal("0.950"),
        after_sli=Decimal("0.9995"),
        cause_removed=True,
        hold_seconds=120,
        coverage_pct=Decimal("0.99"),
    )
    assert complete.cause_removed is True
    assert complete.symptom_resolved is True


def test_saga_reverse_compensations_and_flux_10m_prediction() -> None:
    """Saga compensates in reverse order and predicts Flux 10m silent regression."""
    completed = [
        SagaStepRecord(SagaStepName.SAFETY_CHECKPOINT, "COMPLETED", "k1"),
        SagaStepRecord(SagaStepName.REVERT_PR, "COMPLETED", "k2"),
        SagaStepRecord(SagaStepName.MERGE_SYNC, "COMPLETED", "k3"),
    ]
    comp = plan_reverse_compensations(completed)
    assert not comp.escalate_instead
    assert comp.compensations == ("compensating_pr", "close_pr")

    escalate = plan_reverse_compensations(completed, concurrent_human_edit_detected=True)
    assert escalate.escalate_instead is True
    assert escalate.compensations == ()

    now = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    flux_pred = predict_sync_regression("flux", now, via_git_pr=False)
    assert flux_pred.silent_regression_risk is True
    assert flux_pred.predicted_revert_at == now + timedelta(minutes=10)

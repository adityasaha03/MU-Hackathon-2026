"""Unit tests for §9 IncidentStateMachine."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from app.core.domain.enums import (
    AutonomyLevel,
    DecisionState,
    HistoryEventType,
    IncidentStatus,
    Severity,
)
from app.core.domain.errors import (
    InvalidInputError,
    InvalidStateTransitionError,
    VerificationRequiredError,
)
from app.core.domain.models import Incident
from app.core.domain.state_machine import IncidentStateMachine, TransitionContext


def _make_incident(status: IncidentStatus) -> Incident:
    now = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    return Incident(
        id="INC-001",
        service="payments-api",
        summary="503 spike on payments-api",
        severity=Severity.SEV_1,
        severity_reason="Tier 1 burn > 14.4x",
        status=status,
        decision_state=DecisionState.CONFIRMED,
        autonomy_level=AutonomyLevel.L2,
        error_budget_consumed=Decimal("0.05"),
        error_budget_remaining=Decimal("0.95"),
        version=1,
        created_at=now,
        updated_at=now,
    )


def test_legal_end_to_end_transitions() -> None:
    """Happy-path lifecycle from DETECTED through VERIFYING to RESOLVED."""
    inc = _make_incident(IncidentStatus.DETECTED)
    for target in (
        IncidentStatus.ATTRIBUTING,
        IncidentStatus.ATTRIBUTED,
        IncidentStatus.PLANNING,
        IncidentStatus.AWAITING_APPROVAL,
        IncidentStatus.EXECUTING,
        IncidentStatus.VERIFYING,
    ):
        res = IncidentStateMachine.transition(inc, target, TransitionContext(actor="sre-demo"))
        inc = res.incident
        assert inc.status == target

    closed = IncidentStateMachine.transition(
        inc,
        IncidentStatus.RESOLVED,
        TransitionContext(
            actor="sre-demo",
            verified_recovery=True,
            human_closure_recorded=True,
        ),
    )
    assert closed.new_status == IncidentStatus.RESOLVED
    assert closed.event_type == HistoryEventType.INCIDENT_RESOLVED
    assert closed.incident.decision_state == DecisionState.CONFIRMED


def test_closure_in_executing_or_unverified_raises_verification_required() -> None:
    """Closing in EXECUTING or without verified_recovery raises VERIFICATION_REQUIRED."""
    executing = _make_incident(IncidentStatus.EXECUTING)
    with pytest.raises(VerificationRequiredError):
        IncidentStateMachine.transition(
            executing,
            IncidentStatus.RESOLVED,
            TransitionContext(actor="sre-demo", verified_recovery=False),
        )

    verifying = _make_incident(IncidentStatus.VERIFYING)
    with pytest.raises(VerificationRequiredError):
        IncidentStateMachine.transition(
            verifying,
            IncidentStatus.RESOLVED,
            TransitionContext(actor="sre-demo", verified_recovery=False),
        )


def test_illegal_transition_raises_invalid_state_transition() -> None:
    """Jumping DETECTED -> EXECUTING is illegal."""
    inc = _make_incident(IncidentStatus.DETECTED)
    with pytest.raises(InvalidStateTransitionError):
        IncidentStateMachine.transition(
            inc,
            IncidentStatus.EXECUTING,
            TransitionContext(actor="sre-demo"),
        )


def test_reopen_resolved_and_resume_escalated() -> None:
    """RESOLVED -> ATTRIBUTING requires reason & preserves closure; ESCALATED -> PLANNING works."""
    resolved = _make_incident(IncidentStatus.RESOLVED)
    with pytest.raises(InvalidInputError):
        IncidentStateMachine.transition(
            resolved,
            IncidentStatus.ATTRIBUTING,
            TransitionContext(actor="sre-demo", reason=""),
        )
    reopened = IncidentStateMachine.transition(
        resolved,
        IncidentStatus.ATTRIBUTING,
        TransitionContext(actor="sre-demo", reason="Symptom recurred"),
    )
    assert reopened.prior_closure_preserved is True
    assert reopened.event_type == HistoryEventType.INCIDENT_REOPENED

    escalated = _make_incident(IncidentStatus.ESCALATED)
    resumed = IncidentStateMachine.transition(
        escalated,
        IncidentStatus.PLANNING,
        TransitionContext(actor="platform-demo", reason="Resume after manual check"),
    )
    assert resumed.new_status == IncidentStatus.PLANNING

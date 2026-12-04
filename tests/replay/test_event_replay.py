"""Mandatory §19 deterministic CQRS event-replay verification suite."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.domain.enums import (
    AutonomyLevel,
    DecisionState,
    HistoryEventType,
    IncidentStatus,
    Role,
    Severity,
)
from app.core.domain.models import Incident
from app.core.domain.state_machine import IncidentStateMachine, TransitionContext
from app.core.events.types import DomainEvent


def _replay_status_projection(events: list[DomainEvent]) -> IncidentStatus:
    """Deterministically project IncidentStatus from an ordered DomainEvent stream."""
    t0 = events[0].timestamp
    incident = Incident(
        id="INC-REPLAY",
        service="payments-api",
        summary="Replay test",
        severity=Severity.SEV_1,
        severity_reason="Burn",
        status=IncidentStatus.DETECTED,
        decision_state=DecisionState.UNCONFIRMED,
        autonomy_level=AutonomyLevel.L2,
        error_budget_consumed=Decimal("0"),
        error_budget_remaining=Decimal("1"),
        version=1,
        created_at=t0,
        updated_at=t0,
    )
    mapping: dict[HistoryEventType, IncidentStatus] = {
        HistoryEventType.CAUSE_ATTRIBUTED: IncidentStatus.ATTRIBUTED,
        HistoryEventType.PLAN_PROPOSED: IncidentStatus.PLANNING,
        HistoryEventType.APPROVAL_REQUESTED: IncidentStatus.AWAITING_APPROVAL,
        HistoryEventType.ACTION_EXECUTED: IncidentStatus.EXECUTING,
        HistoryEventType.RECOVERY_VERIFIED: IncidentStatus.VERIFYING,
        HistoryEventType.INCIDENT_RESOLVED: IncidentStatus.RESOLVED,
    }
    for evt in events:
        if evt.event_type == HistoryEventType.INCIDENT_DETECTED:
            continue
        if evt.event_type == HistoryEventType.STAGE_TRANSITIONED:
            incident = IncidentStateMachine.transition(
                incident, IncidentStatus.ATTRIBUTING, TransitionContext(actor=evt.actor)
            ).incident
            continue
        target = mapping.get(evt.event_type)
        if target is not None:
            ctx = TransitionContext(
                actor=evt.actor,
                verified_recovery=(target == IncidentStatus.RESOLVED),
                human_closure_recorded=(target == IncidentStatus.RESOLVED),
            )
            incident = IncidentStateMachine.transition(incident, target, ctx).incident
    return incident.status


def test_cqrs_event_replay_reconstructs_identical_incident_state() -> None:
    """Replaying the same DomainEvent stream twice produces identical terminal state."""
    t0 = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    stream = [
        DomainEvent(
            event_id="EVT-1",
            stream_id="INC-REPLAY",
            sequence=1,
            entity_id="INC-REPLAY",
            event_type=HistoryEventType.INCIDENT_DETECTED,
            stage="detect",
            actor="system",
            role=Role.SRE,
            timestamp=t0,
            note="Detected",
        ),
        DomainEvent(
            event_id="EVT-2",
            stream_id="INC-REPLAY",
            sequence=2,
            entity_id="INC-REPLAY",
            event_type=HistoryEventType.STAGE_TRANSITIONED,
            stage="attribute",
            actor="system",
            role=Role.SRE,
            timestamp=t0 + timedelta(seconds=10),
            note="Attributing",
        ),
        DomainEvent(
            event_id="EVT-3",
            stream_id="INC-REPLAY",
            sequence=3,
            entity_id="INC-REPLAY",
            event_type=HistoryEventType.CAUSE_ATTRIBUTED,
            stage="attribute",
            actor="sre-demo",
            role=Role.SRE,
            timestamp=t0 + timedelta(seconds=20),
            note="Attributed",
        ),
        DomainEvent(
            event_id="EVT-4",
            stream_id="INC-REPLAY",
            sequence=4,
            entity_id="INC-REPLAY",
            event_type=HistoryEventType.PLAN_PROPOSED,
            stage="decide",
            actor="sre-demo",
            role=Role.SRE,
            timestamp=t0 + timedelta(seconds=30),
            note="Plan proposed",
        ),
        DomainEvent(
            event_id="EVT-5",
            stream_id="INC-REPLAY",
            sequence=5,
            entity_id="INC-REPLAY",
            event_type=HistoryEventType.APPROVAL_REQUESTED,
            stage="decide",
            actor="sre-demo",
            role=Role.SRE,
            timestamp=t0 + timedelta(seconds=40),
            note="Approval requested",
        ),
        DomainEvent(
            event_id="EVT-6",
            stream_id="INC-REPLAY",
            sequence=6,
            entity_id="INC-REPLAY",
            event_type=HistoryEventType.ACTION_EXECUTED,
            stage="remediate",
            actor="platform-demo",
            role=Role.PLATFORM_ENGINEER,
            timestamp=t0 + timedelta(seconds=50),
            note="Revert PR merged",
        ),
        DomainEvent(
            event_id="EVT-7",
            stream_id="INC-REPLAY",
            sequence=7,
            entity_id="INC-REPLAY",
            event_type=HistoryEventType.RECOVERY_VERIFIED,
            stage="verify",
            actor="sre-demo",
            role=Role.SRE,
            timestamp=t0 + timedelta(seconds=60),
            note="Verified",
        ),
        DomainEvent(
            event_id="EVT-8",
            stream_id="INC-REPLAY",
            sequence=8,
            entity_id="INC-REPLAY",
            event_type=HistoryEventType.INCIDENT_RESOLVED,
            stage="learn",
            actor="sre-demo",
            role=Role.SRE,
            timestamp=t0 + timedelta(seconds=70),
            note="Closed",
        ),
    ]

    first = _replay_status_projection(stream)
    second = _replay_status_projection(stream)
    assert first == IncidentStatus.RESOLVED
    assert first == second

"""Problem Statement §9 10-status IncidentStateMachine (pure Python, zero external imports)."""

from __future__ import annotations

from dataclasses import dataclass, replace

from app.core.domain.enums import HistoryEventType, IncidentStatus
from app.core.domain.errors import (
    InvalidInputError,
    InvalidStateTransitionError,
    VerificationRequiredError,
)
from app.core.domain.models import Incident

_LEGAL_TRANSITIONS: dict[IncidentStatus, frozenset[IncidentStatus]] = {
    IncidentStatus.DETECTED: frozenset({IncidentStatus.ATTRIBUTING}),
    IncidentStatus.ATTRIBUTING: frozenset({IncidentStatus.ATTRIBUTED, IncidentStatus.NEEDS_REVIEW}),
    IncidentStatus.NEEDS_REVIEW: frozenset({IncidentStatus.ATTRIBUTING}),
    IncidentStatus.ATTRIBUTED: frozenset({IncidentStatus.PLANNING}),
    IncidentStatus.PLANNING: frozenset(
        {
            IncidentStatus.AWAITING_APPROVAL,
            IncidentStatus.EXECUTING,
            IncidentStatus.ESCALATED,
        }
    ),
    IncidentStatus.AWAITING_APPROVAL: frozenset(
        {
            IncidentStatus.EXECUTING,
            IncidentStatus.NEEDS_REVIEW,
            IncidentStatus.ESCALATED,
        }
    ),
    IncidentStatus.EXECUTING: frozenset({IncidentStatus.VERIFYING, IncidentStatus.ESCALATED}),
    IncidentStatus.VERIFYING: frozenset(
        {
            IncidentStatus.RESOLVED,
            IncidentStatus.PLANNING,
            IncidentStatus.ESCALATED,
        }
    ),
    IncidentStatus.ESCALATED: frozenset({IncidentStatus.PLANNING}),
    IncidentStatus.RESOLVED: frozenset({IncidentStatus.ATTRIBUTING}),
}


@dataclass(frozen=True, slots=True)
class TransitionContext:
    """Explicit guard inputs for state transitions."""

    actor: str
    reason: str = ""
    verified_recovery: bool = False
    human_closure_recorded: bool = False


@dataclass(frozen=True, slots=True)
class TransitionResult:
    """Result of a legal state transition."""

    incident: Incident
    previous_status: IncidentStatus
    new_status: IncidentStatus
    event_type: HistoryEventType
    prior_closure_preserved: bool = False


class IncidentStateMachine:
    """Enforces all §9 incident lifecycle transitions by construction."""

    @staticmethod
    def legal_targets(current: IncidentStatus) -> frozenset[IncidentStatus]:
        """Return legal next statuses from current status."""
        return _LEGAL_TRANSITIONS.get(current, frozenset())

    @classmethod
    def transition(
        cls,
        incident: Incident,
        target_status: IncidentStatus,
        context: TransitionContext,
    ) -> TransitionResult:
        """Transition incident to target_status or raise a typed DomainError."""
        current = incident.status

        if target_status == IncidentStatus.RESOLVED:
            if not context.verified_recovery:
                raise VerificationRequiredError(
                    "Closure refused without verified recovery",
                    (
                        f"Cannot close incident {incident.id} from {current.value}: "
                        "record cause_removed=True and symptom_resolved=True verification first."
                    ),
                )
            if not context.human_closure_recorded:
                raise VerificationRequiredError(
                    "Human closure record required",
                    f"Incident {incident.id} requires an explicit human closure record.",
                )

        allowed = cls.legal_targets(current)
        if target_status not in allowed:
            raise InvalidStateTransitionError(
                f"Illegal transition from {current.value} to {target_status.value}",
                (
                    f"Incident {incident.id} is in {current.value}; "
                    f"allowed targets: {sorted(s.value for s in allowed)}."
                ),
            )

        prior_closure_preserved = False
        if current == IncidentStatus.RESOLVED and target_status == IncidentStatus.ATTRIBUTING:
            if not context.reason.strip():
                raise InvalidInputError(
                    "Reopen reason required",
                    f"Reopening resolved incident {incident.id} requires a non-empty reason.",
                )
            prior_closure_preserved = True
            event_type = HistoryEventType.INCIDENT_REOPENED
        elif target_status == IncidentStatus.RESOLVED:
            event_type = HistoryEventType.INCIDENT_RESOLVED
        elif target_status == IncidentStatus.ESCALATED:
            event_type = HistoryEventType.INCIDENT_ESCALATED
        else:
            event_type = HistoryEventType.STAGE_TRANSITIONED

        updated = replace(
            incident,
            status=target_status,
            version=incident.version + 1,
        )
        return TransitionResult(
            incident=updated,
            previous_status=current,
            new_status=target_status,
            event_type=event_type,
            prior_closure_preserved=prior_closure_preserved,
        )

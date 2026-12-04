"""Stage 7 (verify): R12 independent cause_removed vs symptom_resolved verification."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.core.domain.enums import IncidentStatus, LadderLevel


@dataclass(frozen=True, slots=True)
class VerificationOutcome:
    """Result of evaluating recovery verification with hold and coverage checks."""

    cause_removed: bool
    symptom_resolved: bool
    hold_satisfied: bool
    coverage_satisfied: bool
    metastable_storm_detected: bool
    proposed_next_step: LadderLevel | None
    next_status: IncidentStatus
    reason: str


def verify_recovery(
    *,
    before_sli: Decimal,
    after_sli: Decimal,
    cause_removed: bool,
    hold_seconds: int,
    coverage_pct: Decimal,
    retry_amplification: Decimal = Decimal("1.0"),
    min_hold_seconds: int = 120,
    min_coverage_pct: Decimal = Decimal("0.95"),
    target_sli: Decimal = Decimal("0.999"),
    replan_count: int = 0,
    max_replans: int = 2,
) -> VerificationOutcome:
    """Evaluate cause_removed and symptom_resolved independently (R12, Case M)."""
    hold_satisfied = hold_seconds >= min_hold_seconds
    coverage_satisfied = coverage_pct >= min_coverage_pct
    symptom_resolved = after_sli >= target_sli and hold_satisfied and coverage_satisfied

    if cause_removed and symptom_resolved:
        return VerificationOutcome(
            cause_removed=True,
            symptom_resolved=True,
            hold_satisfied=True,
            coverage_satisfied=True,
            metastable_storm_detected=False,
            proposed_next_step=None,
            next_status=IncidentStatus.VERIFYING,
            reason=(
                f"Cause removed and symptom resolved (before={before_sli}, after={after_sli}, "
                f"hold={hold_seconds}s, coverage={coverage_pct}); ready for human closure."
            ),
        )

    # Case M: cause removed, but retry storm keeps symptom_resolved=False
    if cause_removed and not symptom_resolved and retry_amplification > Decimal("1.0"):
        if replan_count >= max_replans:
            return VerificationOutcome(
                cause_removed=True,
                symptom_resolved=False,
                hold_satisfied=hold_satisfied,
                coverage_satisfied=coverage_satisfied,
                metastable_storm_detected=True,
                proposed_next_step=LadderLevel.ESCALATE,
                next_status=IncidentStatus.ESCALATED,
                reason="Metastable retry storm persisted after bounded replans; escalating.",
            )
        return VerificationOutcome(
            cause_removed=True,
            symptom_resolved=False,
            hold_satisfied=hold_satisfied,
            coverage_satisfied=coverage_satisfied,
            metastable_storm_detected=True,
            proposed_next_step=LadderLevel.CIRCUIT_BREAK,
            next_status=IncidentStatus.PLANNING,
            reason=(
                f"Metastable retry storm detected (amplification={retry_amplification}x): "
                "cause is removed but symptom persists; propose held load-shedding step."
            ),
        )

    if not hold_satisfied or not coverage_satisfied:
        return VerificationOutcome(
            cause_removed=cause_removed,
            symptom_resolved=False,
            hold_satisfied=hold_satisfied,
            coverage_satisfied=coverage_satisfied,
            metastable_storm_detected=False,
            proposed_next_step=None,
            next_status=IncidentStatus.VERIFYING,
            reason=(
                f"Verification hold/coverage incomplete (hold={hold_seconds}/{min_hold_seconds}s, "
                f"coverage={coverage_pct}/{min_coverage_pct})."
            ),
        )

    next_status = (
        IncidentStatus.ESCALATED if replan_count >= max_replans else IncidentStatus.PLANNING
    )
    return VerificationOutcome(
        cause_removed=cause_removed,
        symptom_resolved=False,
        hold_satisfied=hold_satisfied,
        coverage_satisfied=coverage_satisfied,
        metastable_storm_detected=False,
        proposed_next_step=LadderLevel.ESCALATE
        if next_status == IncidentStatus.ESCALATED
        else None,
        next_status=next_status,
        reason=f"Recovery incomplete (cause_removed={cause_removed}, after_sli={after_sli}).",
    )

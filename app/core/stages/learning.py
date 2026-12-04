"""Stage 8 (learn): R14 calibration metrics, correction reuse, and real-history PIR builder."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.core.domain.enums import HistoryEventType
from app.core.domain.models import Incident, OperatorCorrection, VerificationRecord, to_bst_iso
from app.core.events.types import DomainEvent


@dataclass(frozen=True, slots=True)
class AttributionOutcome:
    """Evaluated outcome of a single attribution decision for R14 calibration."""

    incident_id: str
    abstained: bool
    confirmed_correct: bool
    insufficient_evidence: bool
    evidence_paths_valid: bool


@dataclass(frozen=True, slots=True)
class CalibrationMetric:
    """Calibration metric with explicit numerator, denominator, and optional rate."""

    name: str
    numerator: int
    denominator: int
    rate: Decimal | None


@dataclass(frozen=True, slots=True)
class CalibrationReport:
    """Full R14 calibration report with explicit denominators and stored corrections."""

    attribution_precision: CalibrationMetric
    correct_abstention_rate: CalibrationMetric
    evidence_path_validity: CalibrationMetric
    sample_size: int
    corrections: tuple[OperatorCorrection, ...]


@dataclass(frozen=True, slots=True)
class PostIncidentReview:
    """Structured PIR derived strictly from persisted DomainEvent and Verification records."""

    incident_id: str
    summary: str
    timeline: tuple[str, ...]
    root_cause: str
    blast_radius_summary: str
    actions_taken: tuple[str, ...]
    verification_outcome: str
    follow_up_items: tuple[str, ...]
    generated_at: datetime
    markdown: str


def _safe_rate(numerator: int, denominator: int) -> Decimal | None:
    if denominator <= 0:
        return None
    return (Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.0001"))


def compute_calibration(
    outcomes: Sequence[AttributionOutcome],
    corrections: Sequence[OperatorCorrection] = (),
) -> CalibrationReport:
    """Compute R14 calibration metrics with explicit denominators (zero-div safe)."""
    non_abstained = [o for o in outcomes if not o.abstained]
    precision_num = sum(1 for o in non_abstained if o.confirmed_correct)
    precision_den = len(non_abstained)

    insufficient = [o for o in outcomes if o.insufficient_evidence]
    abstention_num = sum(1 for o in insufficient if o.abstained)
    abstention_den = len(insufficient)

    ev_num = sum(1 for o in non_abstained if o.evidence_paths_valid)
    ev_den = len(non_abstained)

    return CalibrationReport(
        attribution_precision=CalibrationMetric(
            name="attribution_precision",
            numerator=precision_num,
            denominator=precision_den,
            rate=_safe_rate(precision_num, precision_den),
        ),
        correct_abstention_rate=CalibrationMetric(
            name="correct_abstention_rate",
            numerator=abstention_num,
            denominator=abstention_den,
            rate=_safe_rate(abstention_num, abstention_den),
        ),
        evidence_path_validity=CalibrationMetric(
            name="evidence_path_validity",
            numerator=ev_num,
            denominator=ev_den,
            rate=_safe_rate(ev_num, ev_den),
        ),
        sample_size=len(outcomes),
        corrections=tuple(corrections),
    )


def apply_correction_reuse(
    scored_candidates: Sequence[tuple[int, dict[str, Any], list[str]]],
    corrections: Sequence[OperatorCorrection],
) -> list[tuple[int, dict[str, Any], list[str]]]:
    """Boost candidates matching prior corrections and demote overridden ones."""
    if not corrections:
        return list(scored_candidates)

    adjusted: list[tuple[int, dict[str, Any], list[str]]] = []
    for score, rev, reasons in scored_candidates:
        obj_full = f"{rev.get('object_kind', '')}/{rev.get('object_name', '')}"
        obj_name = str(rev.get("object_name", ""))
        new_score = score
        new_reasons = list(reasons)

        for corr in corrections:
            if corr.corrected_object in (obj_full, obj_name):
                new_score += 10
                new_reasons.append(f"boosted by prior correction {corr.correction_id}")
            elif corr.previous_object in (obj_full, obj_name):
                new_score -= 5
                new_reasons.append(f"demoted by prior correction {corr.correction_id}")

        adjusted.append((new_score, rev, new_reasons))

    adjusted.sort(key=lambda item: item[0], reverse=True)
    return adjusted


def build_post_incident_review(
    incident: Incident,
    events: Sequence[DomainEvent],
    verifications: Sequence[VerificationRecord],
    *,
    generated_at: datetime,
) -> PostIncidentReview:
    """Build PIR strictly from persisted DomainEvent and VerificationRecord history."""
    ordered = sorted(events, key=lambda e: e.timestamp)
    timeline = tuple(
        f"[{to_bst_iso(e.timestamp)}] {e.event_type.value} ({e.actor}): {e.note}"
        for e in ordered
    )
    actions_taken = tuple(
        f"[{to_bst_iso(e.timestamp)}] {e.note}"
        for e in ordered
        if e.event_type in (HistoryEventType.ACTION_EXECUTED, HistoryEventType.ACTION_COMPENSATED)
    )

    if incident.attribution and not incident.attribution.needs_review:
        attr = incident.attribution
        root_cause = (
            f"{attr.object_kind}/{attr.object_name} {attr.field}: "
            f"{attr.previous_value} -> {attr.current_value} (change {attr.change_event})"
        )
    else:
        root_cause = "Unattributed / pending review"

    if incident.blast_radius:
        br = incident.blast_radius
        blast_summary = (
            f"Severity {br.severity.value}; affected={list(br.affected_services)}; "
            f"user_errors={br.user_visible_errors}; amp={br.load_amplification}x"
        )
    else:
        blast_summary = f"Severity {incident.severity.value}; {incident.severity_reason}"

    if verifications:
        latest = verifications[-1]
        verification_outcome = (
            f"cause_removed={latest.cause_removed}, symptom_resolved={latest.symptom_resolved}, "
            f"coverage={latest.coverage_pct}%, before_sli={latest.before_sli}, "
            f"after_sli={latest.after_sli}"
        )
    else:
        verification_outcome = "No verification record recorded"

    follow_ups: list[str] = []
    if incident.attribution and incident.attribution.change_event:
        follow_ups.append(f"Review change {incident.attribution.change_event} guardrails.")
    if not verifications:
        follow_ups.append("Record verification before incident closure.")
    if not follow_ups:
        follow_ups.append("Monitor 30d rolling error budget.")

    md_lines = [
        f"# Post-Incident Review: {incident.id}",
        f"- **Service:** {incident.service}",
        f"- **Summary:** {incident.summary}",
        f"- **Root Cause:** {root_cause}",
        f"- **Blast Radius:** {blast_summary}",
        f"- **Verification:** {verification_outcome}",
        "",
        "## Timeline (BST UTC+06:00)",
        *(f"- {line}" for line in timeline),
        "",
        "## Actions Taken",
        *(f"- {act}" for act in (actions_taken or ("None recorded",))),
        "",
        "## Follow-up Items",
        *(f"- {item}" for item in follow_ups),
    ]

    return PostIncidentReview(
        incident_id=incident.id,
        summary=incident.summary,
        timeline=timeline,
        root_cause=root_cause,
        blast_radius_summary=blast_summary,
        actions_taken=actions_taken,
        verification_outcome=verification_outcome,
        follow_up_items=tuple(follow_ups),
        generated_at=generated_at,
        markdown="\n".join(md_lines),
    )

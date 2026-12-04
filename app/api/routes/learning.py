"""FastAPI routes for R14 learning calibration, PIR generation, and JSONL audit export."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from app.core.domain.enums import AutonomyLevel, DecisionState, IncidentStatus, Severity
from app.core.domain.models import Incident, OperatorCorrection, VerificationRecord
from app.core.events.types import DomainEvent
from app.core.stages.learning import (
    AttributionOutcome,
    CalibrationMetric,
    build_post_incident_review,
    compute_calibration,
)

router = APIRouter(tags=["learning"])


class InMemoryLearningStore:
    """Default stateless/in-memory learning provider (overridden by B14 composition root)."""

    def __init__(self) -> None:
        self.outcomes: list[AttributionOutcome] = []
        self.corrections: list[OperatorCorrection] = []
        self.incidents: dict[str, Incident] = {}
        self.events: dict[str, list[DomainEvent]] = {}
        self.verifications: dict[str, list[VerificationRecord]] = {}


_DEFAULT_STORE = InMemoryLearningStore()


def get_learning_store() -> InMemoryLearningStore:
    """FastAPI dependency returning the active learning store."""
    return _DEFAULT_STORE


def _metric_payload(metric: CalibrationMetric) -> dict[str, Any]:
    return {
        "num": metric.numerator,
        "den": metric.denominator,
        "value": str(metric.rate) if metric.rate is not None else None,
    }


def export_history_jsonl(events: Sequence[DomainEvent | dict[str, Any]]) -> str:
    """Serialize domain/history events into newline-delimited JSONL."""
    lines: list[str] = []
    for evt in events:
        if isinstance(evt, dict):
            lines.append(json.dumps(evt, default=str, sort_keys=True))
        else:
            raw = asdict(evt)
            raw["event_type"] = evt.event_type.value
            raw["role"] = evt.role.value
            lines.append(json.dumps(raw, default=str, sort_keys=True))
    return "\n".join(lines)


@router.get("/learning/calibration")
def get_calibration(
    store: Annotated[InMemoryLearningStore, Depends(get_learning_store)],
) -> dict[str, Any]:
    """Return R14 calibration metrics with explicit denominators and stored corrections."""
    report = compute_calibration(store.outcomes, store.corrections)
    return {
        "attribution_precision": _metric_payload(report.attribution_precision),
        "correct_abstention_rate": _metric_payload(report.correct_abstention_rate),
        "evidence_path_validity": _metric_payload(report.evidence_path_validity),
        "sample_size": report.sample_size,
        "corrections": [
            {
                "id": c.correction_id,
                "incident_id": c.incident_id,
                "previous_object": c.previous_object,
                "corrected_object": c.corrected_object,
                "actor": c.actor,
                "rationale": c.rationale,
                "created_at": c.recorded_at.astimezone(UTC).isoformat(),
            }
            for c in report.corrections
        ],
    }


@router.post("/incidents/{incident_id}/post-incident-review")
def generate_pir(
    incident_id: str,
    store: Annotated[InMemoryLearningStore, Depends(get_learning_store)],
) -> dict[str, Any]:
    """Generate a Post-Incident Review strictly from persisted history events."""
    events = store.events.get(incident_id)
    incident = store.incidents.get(incident_id)
    if incident is None:
        if not events:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "NOT_FOUND",
                    "message": f"Incident {incident_id} not found",
                    "detail": "Verify incident ID before generating post-incident review.",
                },
            )
        from decimal import Decimal

        now = datetime.now(UTC)
        incident = Incident(
            id=incident_id,
            service="unknown",
            summary=f"Incident {incident_id}",
            severity=Severity.UNATTRIBUTED,
            severity_reason="Derived from event history",
            status=IncidentStatus.DETECTED,
            decision_state=DecisionState.UNCONFIRMED,
            autonomy_level=AutonomyLevel.L1,
            error_budget_consumed=Decimal("0"),
            error_budget_remaining=Decimal("1"),
            version=1,
            created_at=now,
            updated_at=now,
        )

    pir = build_post_incident_review(
        incident,
        events or (),
        store.verifications.get(incident_id, ()),
        generated_at=datetime.now(UTC),
    )
    return {
        "incident_id": pir.incident_id,
        "summary": pir.summary,
        "timeline": list(pir.timeline),
        "timeline_count": len(pir.timeline),
        "root_cause": pir.root_cause,
        "blast_radius_summary": pir.blast_radius_summary,
        "actions_taken": list(pir.actions_taken),
        "verification_outcome": pir.verification_outcome,
        "follow_up_items": list(pir.follow_up_items),
        "generated_at": pir.generated_at.astimezone(UTC).isoformat(),
        "markdown": pir.markdown,
    }

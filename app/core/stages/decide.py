"""Stage 5 (decide): build ordered RemediationPlan from Attribution and BlastRadius."""

from __future__ import annotations

from datetime import datetime

from app.core.domain.enums import LadderLevel
from app.core.domain.models import (
    Attribution,
    BlastRadius,
    RemediationAction,
    RemediationPlan,
)
from app.core.policies.recovery_ladder import LADDER_RANK, classify_ladder_level


def build_recovery_plan(
    incident_id: str,
    attribution: Attribution | None,
    blast_radius: BlastRadius | None,
    *,
    plan_id: str,
    created_at: datetime,
    requires_approval: bool = True,
) -> RemediationPlan:
    """Propose an ordered, least-invasive recovery plan (never restarts failing caller)."""
    affected = blast_radius.affected_services if blast_radius else ()

    if attribution is None or attribution.needs_review:
        idem, rev = classify_ladder_level(LadderLevel.ESCALATE)
        escalate_action = RemediationAction(
            action_id=f"{plan_id}-ACT-01",
            ladder_level=LadderLevel.ESCALATE,
            action="escalate",
            target=affected[0] if affected else "unattributed",
            args={"reason": "Attribution insufficient; manual review required"},
            idempotency_class=idem,
            reversibility=rev,
            blast_radius_services=affected,
            idempotency_key=f"{incident_id}:{plan_id}:escalate",
        )
        return RemediationPlan(
            plan_id=plan_id,
            incident_id=incident_id,
            actions=(escalate_action,),
            requires_approval=False,
            status="PROPOSED",
            created_at=created_at,
        )

    target = f"{attribution.object_kind}/{attribution.object_name}"
    actions: list[RemediationAction] = []

    # Step 1 (least invasive): bounded circuit-break / shed if retry storm or overload
    cb_idem, cb_rev = classify_ladder_level(LadderLevel.CIRCUIT_BREAK)
    actions.append(
        RemediationAction(
            action_id=f"{plan_id}-ACT-01",
            ladder_level=LadderLevel.CIRCUIT_BREAK,
            action="circuit_break",
            target=target,
            args={"mode": "bounded_shed", "field": attribution.field},
            idempotency_class=cb_idem,
            reversibility=cb_rev,
            blast_radius_services=affected,
            idempotency_key=f"{incident_id}:{plan_id}:circuit_break",
        )
    )

    # Step 2: field-level rollback of attributed change
    rb_idem, rb_rev = classify_ladder_level(LadderLevel.ROLL_BACK)
    actions.append(
        RemediationAction(
            action_id=f"{plan_id}-ACT-02",
            ladder_level=LadderLevel.ROLL_BACK,
            action="roll_back",
            target=target,
            args={
                "field": attribution.field,
                "previous_value": attribution.previous_value,
                "current_value": attribution.current_value,
                "change_event": attribution.change_event,
            },
            idempotency_class=rb_idem,
            reversibility=rb_rev,
            blast_radius_services=affected,
            idempotency_key=f"{incident_id}:{plan_id}:roll_back:{attribution.change_event}",
        )
    )

    ordered = tuple(sorted(actions, key=lambda a: LADDER_RANK[a.ladder_level]))
    return RemediationPlan(
        plan_id=plan_id,
        incident_id=incident_id,
        actions=ordered,
        requires_approval=requires_approval,
        status="PROPOSED",
        created_at=created_at,
    )

"""Stage 6 (remediate_saga): R11 Git-native Saga orchestrator and sync-window predictor."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class SagaStepName(StrEnum):
    """Ordered R11 Git-native remediation Saga steps."""

    SAFETY_CHECKPOINT = "safety_checkpoint"
    REVERT_PR = "revert_pr"
    APPROVAL_CI = "approval_ci"
    MERGE_SYNC = "merge_sync"
    VERIFY = "verify"


SAGA_STEP_ORDER: tuple[SagaStepName, ...] = (
    SagaStepName.SAFETY_CHECKPOINT,
    SagaStepName.REVERT_PR,
    SagaStepName.APPROVAL_CI,
    SagaStepName.MERGE_SYNC,
    SagaStepName.VERIFY,
)


@dataclass(frozen=True, slots=True)
class SagaStepRecord:
    """Recorded execution state of a single Saga step."""

    step: SagaStepName
    status: str  # COMPLETED | FAILED | COMPENSATED | SKIPPED
    idempotency_key: str
    compensation_action: str | None = None
    detail: str = ""


@dataclass(frozen=True, slots=True)
class SyncRegressionPrediction:
    """Predicts Flux-style 10-minute silent regression vs ArgoCD sync behavior."""

    controller: str
    silent_regression_risk: bool
    predicted_revert_at: datetime | None
    explanation: str


@dataclass(frozen=True, slots=True)
class SagaCompensationPlan:
    """Reverse-order compensations for completed mutable Saga steps."""

    compensations: tuple[str, ...]
    escalate_instead: bool
    reason: str


def predict_sync_regression(
    controller: str,
    last_apply_at: datetime,
    *,
    flux_reconcile_seconds: int = 600,
    via_git_pr: bool = False,
) -> SyncRegressionPrediction:
    """Predict Flux 10-minute silent regression when out-of-band apply bypasses Git."""
    ctrl = controller.lower()
    if via_git_pr:
        return SyncRegressionPrediction(
            controller=ctrl,
            silent_regression_risk=False,
            predicted_revert_at=None,
            explanation="Change applied via approved Git PR; controller will converge cleanly.",
        )
    if ctrl == "flux":
        revert_at = last_apply_at + timedelta(seconds=flux_reconcile_seconds)
        return SyncRegressionPrediction(
            controller="flux",
            silent_regression_risk=True,
            predicted_revert_at=revert_at,
            explanation=(
                f"Flux reconciles every {flux_reconcile_seconds}s (10m); out-of-band write "
                f"will silently regress at {revert_at.isoformat()}."
            ),
        )
    return SyncRegressionPrediction(
        controller=ctrl,
        silent_regression_risk=True,
        predicted_revert_at=last_apply_at,
        explanation=f"{ctrl} self-heal reconciles immediately on drift.",
    )


def plan_reverse_compensations(
    completed_steps: tuple[SagaStepRecord, ...] | list[SagaStepRecord],
    *,
    concurrent_human_edit_detected: bool = False,
) -> SagaCompensationPlan:
    """Compute reverse-order compensations, escalating if concurrent human edits exist."""
    if concurrent_human_edit_detected:
        return SagaCompensationPlan(
            compensations=(),
            escalate_instead=True,
            reason=(
                "Concurrent human edit detected after Saga step; "
                "escalating instead of overwriting human changes."
            ),
        )

    compensations: list[str] = []
    for record in reversed(completed_steps):
        if record.status != "COMPLETED":
            continue
        if record.step == SagaStepName.MERGE_SYNC:
            compensations.append("compensating_pr")
        elif record.step == SagaStepName.REVERT_PR:
            compensations.append("close_pr")
    return SagaCompensationPlan(
        compensations=tuple(compensations),
        escalate_instead=False,
        reason="Reverse-order compensations computed for completed mutable steps.",
    )

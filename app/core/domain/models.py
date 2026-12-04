"""Pure frozen domain dataclasses and time/precision helpers (zero external imports)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.core.domain.enums import (
    ApprovalDecision,
    AutonomyLevel,
    BudgetingStrategy,
    ChangeSource,
    DecisionState,
    IdempotencyClass,
    IncidentStatus,
    LadderLevel,
    Reversibility,
    Role,
    Severity,
)

BST_TZ = timezone(timedelta(hours=6), name="BST")


def to_utc(dt: datetime | str) -> datetime:
    """Parse or normalize an offset-aware datetime to UTC."""
    if isinstance(dt, str):
        normalized = dt.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
    else:
        parsed = dt
    if parsed.tzinfo is None:
        raise ValueError(f"Timestamp must include explicit timezone offset: {dt!r}")
    return parsed.astimezone(UTC)


def to_bst_iso(dt: datetime | str) -> str:
    """Convert an offset-aware datetime to Bangladesh Standard Time (+06:00) ISO 8601."""
    return to_utc(dt).astimezone(BST_TZ).isoformat()


def require_finite(value: float, name: str = "value") -> float:
    """Reject NaN or Infinity in numeric domain fields (ARCHITECTURE.md §6)."""
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return value


@dataclass(frozen=True, slots=True)
class ServiceNode:
    """Kolapata Pay service node with explicit dependency edges and control-plane objects."""

    id: str
    name: str
    owning_team: str
    on_edge_path: bool
    dependencies: tuple[str, ...] = ()
    control_plane_objects: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RequestObservation:
    """Normalized request observation derived from fixture or live edge telemetry."""

    observation_id: str
    run_id: str
    request_id: str
    timestamp: datetime
    route: str
    service: str
    status_code: int
    outcome: str
    attempt_number: int = 1
    is_canary: bool = False
    mesh_rejected: bool = False
    is_retry_attempt: bool = False
    latency_ms: float = 0.0
    merchant_id: str | None = None
    response_flags: str = ""


@dataclass(frozen=True, slots=True)
class MetricSample:
    """Single timestamped metric sample with optional exemplar trace link."""

    timestamp: datetime
    value: float
    exemplar_trace_id: str | None = None

    def __post_init__(self) -> None:
        require_finite(self.value, "MetricSample.value")


@dataclass(frozen=True, slots=True)
class MetricSeries:
    """Normalized metric series preserving both canonical and raw labels."""

    metric_name: str
    service: str
    labels: dict[str, str]
    raw_labels: dict[str, str]
    samples: tuple[MetricSample, ...]


@dataclass(frozen=True, slots=True)
class LogLine:
    """Normalized log entry with correlation identifiers."""

    timestamp: datetime
    service: str
    level: str
    message: str
    trace_id: str | None = None
    request_id: str | None = None
    attributes: dict[str, str] = field(default_factory=dict)
    raw_attributes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TraceSpan:
    """Normalized trace span supporting orphan CLIENT span detection."""

    trace_id: str
    span_id: str
    parent_span_id: str | None
    service: str
    operation: str
    kind: str
    status_code: str
    http_status: int | None
    start_time: datetime
    duration_ms: float
    request_id: str | None = None
    attributes: dict[str, str] = field(default_factory=dict)
    raw_attributes: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class QueryRecord:
    """Persisted record of an executed telemetry query."""

    backend: str
    query_text: str
    interval_start: datetime
    interval_end: datetime
    clickable_url: str
    result_ids: tuple[str, ...] = ()
    error: str | None = None
    duration_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class EvidenceGap:
    """Explicitly recorded gap when telemetry is missing, degraded, or unjoinable."""

    gap_type: str
    backend: str
    description: str
    degraded: bool = True
    recoverable: bool = False


@dataclass(frozen=True, slots=True)
class EvidenceBatch:
    """Typed telemetry query result carrying signals, query records, and explicit gaps."""

    metrics: tuple[MetricSeries, ...] = ()
    logs: tuple[LogLine, ...] = ()
    traces: tuple[TraceSpan, ...] = ()
    queries: tuple[QueryRecord, ...] = ()
    gaps: tuple[EvidenceGap, ...] = ()
    degraded: bool = False


@dataclass(frozen=True, slots=True)
class ConfigRevision:
    """Normalized change-event record across Git, GitOps, K8s audit, and feature flags."""

    revision_id: str
    source: ChangeSource
    object_kind: str
    object_name: str
    field_path: str
    previous_value: str
    current_value: str
    author: str
    merger: str | None
    service_account: str | None
    committed_at: datetime
    effective_sync_at: datetime | None = None
    is_emergency: bool = False
    emergency_id: str | None = None
    self_heal_managed: bool = False


@dataclass(frozen=True, slots=True)
class ExclusionRule:
    """Configurable SLI exclusion rule with human-readable explanation."""

    id: str
    description: str
    field: str
    operator: str
    value: str | bool
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class BurnTierConfig:
    """Single paired multi-window burn-rate tier definition."""

    tier: int
    name: str
    long_window_minutes: int
    short_window_minutes: int
    burn_rate_threshold: Decimal
    severity_hint: Severity


@dataclass(frozen=True, slots=True)
class SLOConfig:
    """Service SLO configuration externalized from code."""

    id: str
    service: str
    objective: Decimal
    window_days: int
    budgeting_strategy: BudgetingStrategy
    burn_tiers: tuple[BurnTierConfig, ...]
    exclusions: tuple[ExclusionRule, ...]
    latency_target_ms: int = 500
    low_traffic_min_requests: int = 100
    version: int = 1


@dataclass(frozen=True, slots=True)
class TierEvaluation:
    """Visible decision for one paired burn-rate tier."""

    tier: int
    name: str
    long_burn_rate: Decimal
    short_burn_rate: Decimal
    threshold: Decimal
    firing: bool


@dataclass(frozen=True, slots=True)
class SLOResult:
    """Honest SLI/SLO evaluation output with exclusions, counterfactuals, and burn tiers."""

    service: str
    numerator_success: int
    denominator_eligible: int
    raw_total: int
    sli_value: Decimal
    error_budget_remaining: Decimal
    error_budget_consumed: Decimal
    excluded_counts: dict[str, int]
    counterfactual_sli: dict[str, Decimal]
    tier_evaluations: tuple[TierEvaluation, ...]
    coverage: Decimal
    low_traffic_triggered: bool
    evaluated_at: datetime
    config_version: int


@dataclass(frozen=True, slots=True)
class Attribution:
    """Evidence-backed root cause attribution record."""

    object_kind: str
    object_name: str
    field: str
    previous_value: str
    current_value: str
    change_event: str
    actor: str
    ruled_out: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    missing_evidence: tuple[str, ...] = ()
    needs_review: bool = False


@dataclass(frozen=True, slots=True)
class BlastRadius:
    """Directed blast-radius and retry-amplification computation (R3)."""

    affected_services: tuple[str, ...]
    affected_routes: tuple[str, ...]
    affected_journeys: tuple[str, ...]
    user_visible_errors: int
    internal_failed_attempts: int
    attempts_per_failed_request: Decimal
    load_amplification: Decimal
    severity: Severity
    severity_reason: str


@dataclass(frozen=True, slots=True)
class RemediationAction:
    """Single typed action on the ordered recovery ladder."""

    action_id: str
    ladder_level: LadderLevel
    action: str
    target: str
    args: dict[str, Any]
    idempotency_class: IdempotencyClass
    reversibility: Reversibility
    blast_radius_services: tuple[str, ...]
    precondition_version: int | None = None
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class RemediationPlan:
    """Ordered remediation plan proposed for an incident."""

    plan_id: str
    incident_id: str
    actions: tuple[RemediationAction, ...]
    requires_approval: bool
    status: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ApprovalRecord:
    """Human approval/edit/reject/escalate decision bound to exact args digest."""

    approval_id: str
    plan_id: str
    action_id: str | None
    decision: ApprovalDecision
    args_digest: str
    actor: str
    role: Role
    rationale: str
    decided_at: datetime


@dataclass(frozen=True, slots=True)
class VerificationRecord:
    """Independent cause_removed vs symptom_resolved verification record (R12)."""

    verification_id: str
    incident_id: str
    cause_removed: bool
    symptom_resolved: bool
    hold_seconds: int
    coverage_pct: Decimal
    before_sli: Decimal
    after_sli: Decimal
    metastable_storm_detected: bool
    verified_at: datetime
    actor: str


@dataclass(frozen=True, slots=True)
class TrajectoryStep:
    """Single recorded step in the bounded agent loop (R15)."""

    step_index: int
    input_digest: str
    reasoning_summary: str
    tool_name: str
    tool_args: dict[str, Any]
    tool_result_summary: str
    guard_decisions: tuple[str, ...]
    duration_ms: float
    tokens_used: int
    model_version: str


@dataclass(frozen=True, slots=True)
class OperatorCorrection:
    """Stored human correction reused for calibration and future attribution (R14)."""

    correction_id: str
    incident_id: str
    previous_object: str
    corrected_object: str
    actor: str
    rationale: str
    recorded_at: datetime


@dataclass(frozen=True, slots=True)
class Incident:
    """Core Incident aggregate with separate processing status and decision state."""

    id: str
    service: str
    summary: str
    severity: Severity
    severity_reason: str
    status: IncidentStatus
    decision_state: DecisionState
    autonomy_level: AutonomyLevel
    error_budget_consumed: Decimal
    error_budget_remaining: Decimal
    version: int
    created_at: datetime
    updated_at: datetime
    attribution: Attribution | None = None
    blast_radius: BlastRadius | None = None

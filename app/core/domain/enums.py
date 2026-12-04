"""Pure domain enumerations for CHA-BAGAN OPS AI (zero external imports)."""

from __future__ import annotations

from enum import StrEnum


class IncidentStatus(StrEnum):
    """Exact 10-status incident lifecycle from Problem Statement §9."""

    DETECTED = "DETECTED"
    ATTRIBUTING = "ATTRIBUTING"
    ATTRIBUTED = "ATTRIBUTED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    PLANNING = "PLANNING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    RESOLVED = "RESOLVED"
    ESCALATED = "ESCALATED"


class DecisionState(StrEnum):
    """Human confirmation state kept separate from processing status (REQ-011)."""

    UNCONFIRMED = "UNCONFIRMED"
    CONFIRMED = "CONFIRMED"
    OVERRIDDEN = "OVERRIDDEN"
    DECLINED = "DECLINED"


class Severity(StrEnum):
    """Impact-based severity levels (REQ-006)."""

    SEV_1 = "SEV-1"
    SEV_2 = "SEV-2"
    SEV_3 = "SEV-3"
    UNATTRIBUTED = "UNATTRIBUTED"


class Role(StrEnum):
    """6 seeded RBAC roles (Q-007, ARCHITECTURE.md §5)."""

    SRE = "sre"
    PLATFORM_ENGINEER = "platform_engineer"
    SERVICE_OWNER = "service_owner"
    ENGINEERING_MANAGER = "engineering_manager"
    VIEWER = "viewer"
    SECURITY_REVIEWER = "security_reviewer"


class AutonomyLevel(StrEnum):
    """Bounded agent autonomy levels (R15)."""

    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"


class LadderLevel(StrEnum):
    """Ordered recovery ladder least-to-most invasive (R4)."""

    RETRY_WITH_BACKOFF = "retry_with_backoff"
    REFRESH = "refresh"
    CIRCUIT_BREAK = "circuit_break"
    FALL_BACK = "fall_back"
    ROLL_BACK = "roll_back"
    QUARANTINE = "quarantine"
    ESCALATE = "escalate"


class IdempotencyClass(StrEnum):
    """Action idempotency classification (R4, R5)."""

    IDEMPOTENT = "idempotent"
    NON_IDEMPOTENT = "non_idempotent"
    IRREVERSIBLE = "irreversible"


class Reversibility(StrEnum):
    """Reversibility assessment attached to every proposed action."""

    REVERSIBLE = "reversible"
    PARTIALLY_REVERSIBLE = "partially_reversible"
    IRREVERSIBLE = "irreversible"


class HistoryEventType(StrEnum):
    """13 minimum PS §9 event types plus R11/R14/R15/R16 audit events."""

    INCIDENT_DETECTED = "incident_detected"
    INDICATOR_COMPUTED = "indicator_computed"
    CAUSE_ATTRIBUTED = "cause_attributed"
    CAUSE_DECLINED = "cause_declined"
    SEVERITY_CHANGED = "severity_changed"
    PLAN_PROPOSED = "plan_proposed"
    APPROVAL_REQUESTED = "approval_requested"
    ACTION_EXECUTED = "action_executed"
    ACTION_REPLAYED = "action_replayed"
    ACTION_REFUSED = "action_refused"
    RECOVERY_VERIFIED = "recovery_verified"
    INCIDENT_RESOLVED = "incident_resolved"
    INCIDENT_ESCALATED = "incident_escalated"
    INCIDENT_REOPENED = "incident_reopened"
    ACTION_COMPENSATED = "action_compensated"
    GUARDRAIL_TRIGGERED = "guardrail_triggered"
    KILL_SWITCH_ACTIVATED = "kill_switch_activated"
    CORRECTION_RECORDED = "correction_recorded"
    APPROVAL_DECIDED = "approval_decided"
    STAGE_TRANSITIONED = "stage_transitioned"
    AGENT_TAKEOVER = "agent_takeover"
    AGENT_RESUMED = "agent_resumed"


class ErrorCode(StrEnum):
    """Mandated §12 error codes."""

    INVALID_INPUT = "INVALID_INPUT"
    NOT_FOUND = "NOT_FOUND"
    FORBIDDEN = "FORBIDDEN"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    INVALID_STATE_TRANSITION = "INVALID_STATE_TRANSITION"
    RECENT_HUMAN_CHANGE = "RECENT_HUMAN_CHANGE"
    SELF_HEAL_CONFLICT = "SELF_HEAL_CONFLICT"
    VERIFICATION_REQUIRED = "VERIFICATION_REQUIRED"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"


class ChangeSource(StrEnum):
    """Four normalized change-event sources (R10)."""

    GIT = "git"
    GITOPS = "gitops"
    K8S_AUDIT = "k8s_audit"
    FEATURE_FLAG = "feature_flag"


class BudgetingStrategy(StrEnum):
    """SLO error-budgeting strategy (R8)."""

    OCCURRENCES = "occurrences"
    TIMESLICES = "timeslices"


class ApprovalDecision(StrEnum):
    """Human approval decisions (R4, R15)."""

    APPROVED = "approved"
    EDITED = "edited"
    REJECTED = "rejected"
    ESCALATED = "escalated"

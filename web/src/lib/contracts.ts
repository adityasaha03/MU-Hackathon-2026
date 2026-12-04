/**
 * Shared TypeScript contracts mirroring docs/API_REFERENCE.md and app/core/domain/.
 * Zero `any` allowed (strict TypeScript).
 */

export type IncidentStatus =
  | "DETECTED"
  | "ATTRIBUTING"
  | "ATTRIBUTED"
  | "NEEDS_REVIEW"
  | "PLANNING"
  | "AWAITING_APPROVAL"
  | "EXECUTING"
  | "VERIFYING"
  | "RESOLVED"
  | "ESCALATED";

export type DecisionState = "UNCONFIRMED" | "CONFIRMED" | "OVERRIDDEN" | "DECLINED";

export type Severity = "SEV-1" | "SEV-2" | "SEV-3" | "UNATTRIBUTED";

export type Role =
  | "sre"
  | "platform_engineer"
  | "service_owner"
  | "engineering_manager"
  | "viewer"
  | "security_reviewer";

export type AutonomyLevel = "L0" | "L1" | "L2" | "L3";

export type LadderLevel =
  | "retry_with_backoff"
  | "refresh"
  | "circuit_break"
  | "fall_back"
  | "roll_back"
  | "quarantine"
  | "escalate";

export type IdempotencyClass = "idempotent" | "non_idempotent" | "irreversible";

export type Reversibility = "reversible" | "partially_reversible" | "irreversible";

export type ChangeSource = "git" | "gitops" | "k8s_audit" | "feature_flag";

export type BudgetingStrategy = "occurrences" | "timeslices";

export type ApprovalDecision = "approved" | "edited" | "rejected" | "escalated";

export type ErrorCode =
  | "INVALID_INPUT"
  | "NOT_FOUND"
  | "FORBIDDEN"
  | "APPROVAL_REQUIRED"
  | "INVALID_STATE_TRANSITION"
  | "RECENT_HUMAN_CHANGE"
  | "SELF_HEAL_CONFLICT"
  | "VERIFICATION_REQUIRED"
  | "DEPENDENCY_UNAVAILABLE";

export type HistoryEventType =
  | "incident_detected"
  | "indicator_computed"
  | "cause_attributed"
  | "cause_declined"
  | "severity_changed"
  | "plan_proposed"
  | "approval_requested"
  | "action_executed"
  | "action_replayed"
  | "action_refused"
  | "recovery_verified"
  | "incident_resolved"
  | "incident_escalated"
  | "incident_reopened"
  | "action_compensated"
  | "guardrail_triggered"
  | "kill_switch_activated"
  | "correction_recorded"
  | "approval_decided"
  | "stage_transitioned"
  | "agent_takeover"
  | "agent_resumed";

export interface ApiErrorBody {
  error: ErrorCode;
  message: string;
  detail: string;
}

export interface ServiceDto {
  id: string;
  name: string;
  owning_team: string;
  on_edge_path: boolean;
  dependencies: string[];
  control_plane_objects: string[];
}

export interface TierEvaluationDto {
  tier: number;
  name: string;
  long_burn_rate: string;
  short_burn_rate: string;
  threshold: string;
  firing: boolean;
}

export interface SloEvaluationDto {
  numerator_success: number;
  denominator_eligible: number;
  raw_total: number;
  sli_value: string;
  error_budget_remaining: string;
  error_budget_consumed: string;
  excluded_counts: Record<string, number>;
  counterfactual_sli: Record<string, string>;
  tier_evaluations: TierEvaluationDto[];
  coverage: string;
  low_traffic_triggered: boolean;
}

export interface SloDto {
  id: string;
  service: string;
  objective: string;
  window_days: number;
  exclusions: Array<{
    id: string;
    description: string;
    field: string;
    operator: string;
    value: string | boolean;
    enabled: boolean;
  }>;
  page_burn_rate: string;
  page_windows: number[];
  latency_target_ms: number;
  low_traffic_min_requests: number;
  strategy: BudgetingStrategy;
  current_evaluation: SloEvaluationDto | null;
}

export interface QueryRecordDto {
  backend: string;
  query_text: string;
  interval_start: string;
  interval_end: string;
  clickable_url: string;
  result_ids: string[];
  error: string | null;
  duration_ms: number;
}

export interface EvidenceGapDto {
  gap_type: string;
  backend: string;
  description: string;
  degraded: boolean;
  recoverable: boolean;
}

export interface ObservationsDto {
  requests: Array<Record<string, unknown>>;
  metrics: Array<Record<string, unknown>>;
  logs: Array<Record<string, unknown>>;
  spans: Array<Record<string, unknown>>;
  query_records: QueryRecordDto[];
  gaps: EvidenceGapDto[];
}

export interface BlastRadiusDto {
  affected_services: string[];
  affected_routes: string[];
  affected_journeys: string[];
  user_visible_errors: number;
  internal_failed_attempts: number;
  attempts_per_failed_request: string;
  load_amplification: string;
  severity: Severity;
  severity_reason: string;
}

export interface AttributionDto {
  object_kind: string;
  object_name: string;
  field: string;
  previous_value: string;
  current_value: string;
  change_event: string;
  actor: string;
  ruled_out: string[];
  evidence_ids: string[];
  missing_evidence: string[];
  needs_review: boolean;
}

export interface IncidentSummaryDto {
  id: string;
  service: string;
  summary: string;
  severity: Severity;
  severity_reason: string;
  status: IncidentStatus;
  decision_state: DecisionState;
  attributed_cause: AttributionDto | null;
  blast_radius: BlastRadiusDto | null;
  error_budget_consumed: string;
  error_budget_remaining: string;
  created_at: string;
  updated_at: string;
}

export interface HistoryEventDto {
  id: string;
  entity_id: string;
  event_type: HistoryEventType;
  stage: string;
  actor: string;
  role: Role;
  timestamp: string;
  note: string;
  before_value: Record<string, unknown> | null;
  after_value: Record<string, unknown> | null;
  evidence_ids: string[];
}

export interface IncidentDetailDto {
  incident: IncidentSummaryDto;
  indicator: SloEvaluationDto | null;
  attribution: AttributionDto | null;
  evidence_links: Array<Record<string, unknown>>;
  query_records: QueryRecordDto[];
  blast_radius: BlastRadiusDto | null;
  plans: Array<Record<string, unknown>>;
  approvals: Array<Record<string, unknown>>;
  verifications: Array<Record<string, unknown>>;
  trajectory: Array<Record<string, unknown>>;
  history: HistoryEventDto[];
}

export interface AuthSwitchRoleResponseDto {
  actor_id: string;
  role: Role;
  token: string;
  permissions: string[];
}

export interface AuthMeResponseDto {
  actor_id: string;
  role: Role;
  permissions: string[];
}

export interface ExecuteActionRequestDto {
  plan_id: string;
  action_id: string;
  action: string;
  target: string;
  actor: string;
  idempotency_key: string;
}

export interface ExecuteActionResponseDto {
  action_id: string;
  idempotency_key: string;
  status: string;
  replayed: boolean;
  outbox_job_id: string;
  original_outcome?: Record<string, unknown> | null;
}

export interface NotificationDto {
  notification_id: string;
  event_id: string;
  kind: string;
  recipient: string;
  state: "PENDING" | "SENT" | "FAILED" | "BLOCKED";
  channel: string;
  created_at: string;
}

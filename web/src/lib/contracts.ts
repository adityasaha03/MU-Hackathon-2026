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

export interface UpdateSloRequestDto {
  objective: string;
  window_days: number;
  exclusions: Array<{
    id: string;
    enabled: boolean;
  }>;
  latency_target_ms: number;
  strategy: BudgetingStrategy;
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

export interface ObservationsQueryParams {
  service?: string;
  run_id?: string;
  window_start?: string;
  window_end?: string;
  kind?: "request" | "metric" | "log" | "span";
  limit?: number;
}

export interface IncidentsQueryParams {
  severity?: Severity;
  status?: IncidentStatus;
  service?: string;
}

export interface RevisionsQueryParams {
  service?: string;
  source?: string;
  since?: string;
}

export interface SubmitAttributionRequestDto {
  object_kind?: string;
  object_name?: string;
  field?: string;
  previous_value?: string;
  current_value?: string;
  change_event?: string;
  actor: string;
  ruled_out?: string[];
  action?: "decline";
  missing_evidence?: string[];
  question?: string;
}

export interface SubmitAttributionResponseDto {
  incident_id: string;
  status: "ATTRIBUTED" | "NEEDS_REVIEW";
  decision_state: DecisionState;
  attribution: AttributionDto | null;
  event_id: string;
}

export interface PatchIncidentRequestDto {
  severity?: Severity;
  severity_reason?: string;
  status?: "NEEDS_REVIEW" | "ATTRIBUTING" | "PLANNING";
  reason: string;
  actor: string;
}

export interface PlanActionInputDto {
  ladder_level: number;
  action: string;
  target: string;
  args: Record<string, unknown>;
  idempotency_class: string;
  reversibility: string;
  blast_radius: string;
  precondition_version?: string;
}

export interface CreatePlanRequestDto {
  actions: PlanActionInputDto[];
  actor: string;
}

export interface CreatePlanResponseDto {
  plan_id: string;
  incident_id: string;
  status: string;
  actions: PlanActionInputDto[];
  safety_gate_results: Array<Record<string, unknown>>;
  requires_approval: boolean;
}

export interface SubmitApprovalRequestDto {
  plan_id: string;
  action_id?: string;
  decision: "approved" | "edited" | "rejected" | "escalated";
  args_digest: string;
  edited_actions?: PlanActionInputDto[];
  rationale: string;
  actor: string;
}

export interface SubmitApprovalResponseDto {
  plan_id: string;
  approval_state: string;
  incident_status: IncidentStatus;
  event_id: string;
}

export interface SubmitVerificationRequestDto {
  cause_removed: boolean;
  symptom_resolved: boolean;
  hold_seconds: number;
  coverage_pct: number;
  before_sli: number;
  after_sli: number;
  actor: string;
  note?: string;
}

export interface SubmitVerificationResponseDto {
  incident_id: string;
  status: "VERIFYING" | "PLANNING" | "ESCALATED";
  cause_removed: boolean;
  symptom_resolved: boolean;
  metastable_storm_detected: boolean;
  event_id: string;
}

export interface CloseIncidentRequestDto {
  actor: string;
  note: string;
}

export interface CloseIncidentResponseDto {
  incident_id: string;
  status: "RESOLVED";
  event_id: string;
}

export interface AgentControlRequestDto {
  incident_id?: string;
  command: "set_autonomy" | "kill_switch" | "take_over" | "resume";
  autonomy_level?: AutonomyLevel;
  actor: string;
  rationale: string;
}

export interface AgentControlResponseDto {
  incident_id: string | null;
  autonomy_level: AutonomyLevel;
  kill_switch_active: boolean;
  command: string;
  event_id: string;
}

export interface SelfAlertDto {
  id: string;
  alert_name: string;
  state: "FIRING" | "CLEARED";
  condition_detail: string;
  fired_at: string;
  cleared_at: string | null;
}

export interface AlertsResponseDto {
  platform_slo_healthy: boolean;
  dead_mans_switch_ok: boolean;
  degraded_flags: string[];
  alerts: SelfAlertDto[];
}

export interface CalibrationMetricDto {
  name: string;
  numerator: number;
  denominator: number;
  value: string;
}

export interface CalibrationResponseDto {
  metrics: CalibrationMetricDto[];
  corrections: Array<{
    id: string;
    incident_id: string;
    service_id: string;
    failure_mechanism: string;
    rationale: string;
    actor: string;
    created_at: string;
  }>;
}

export interface PostIncidentReviewDto {
  incident_id: string;
  summary: string;
  timeline_count: number;
  generated_at: string;
  markdown: string;
}

export interface ReplayRequestDto {
  scenario_id: string;
  mode: "fixture" | "otel_live";
  reasoning_adapter?: "rules" | "gemini" | "fault";
}

export interface ReplayResponseDto {
  run_id: string;
  scenario_id: string;
  mode: "fixture" | "otel_live";
  reasoning_adapter: string;
  incident_id: string;
  event_id: string;
}

export interface EventsStreamResponseDto {
  events: Array<{
    audit_seq: number;
    id: string;
    entity_id: string;
    event_type: string;
    stage: string;
    actor: string;
    timestamp: string;
    note: string;
  }>;
  last_seq: number;
}

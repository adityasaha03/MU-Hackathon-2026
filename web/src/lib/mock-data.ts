import type {
  AuthSwitchRoleResponseDto,
  HistoryEventDto,
  IncidentDetailDto,
  IncidentSummaryDto,
  ObservationsDto,
  Role,
  ServiceDto,
  SloDto,
} from "./contracts";

export const ROLE_ACTORS: Record<Role, { actorId: string; permissions: string[] }> = {
  sre: {
    actorId: "sre-demo",
    permissions: [
      "read:operational",
      "replay:scenarios",
      "incident:confirm_attribution",
      "incident:decline_attribution",
      "incident:change_severity",
      "incident:propose_plan",
      "action:execute_l3_safe",
      "agent:lower_autonomy",
      "agent:kill_switch",
      "agent:takeover",
      "incident:verify",
      "incident:close",
    ],
  },
  platform_engineer: {
    actorId: "platform-demo",
    permissions: [
      "read:operational",
      "slo:write",
      "plan:approve",
      "plan:edit",
      "plan:reject",
      "action:execute_approved",
      "agent:set_autonomy",
      "agent:kill_switch",
      "incident:verify",
      "incident:close",
    ],
  },
  service_owner: {
    actorId: "service-owner-demo",
    permissions: [
      "read:operational",
      "incident:confirm_attribution",
      "incident:correct_attribution",
      "incident:decline_attribution",
      "incident:supply_review",
      "plan:edit_owned",
      "plan:reject_owned",
    ],
  },
  engineering_manager: {
    actorId: "manager-demo",
    permissions: [
      "read:operational",
      "read:calibration",
      "review:generate_pir",
      "plan:approve_budget_escalation",
    ],
  },
  viewer: {
    actorId: "viewer-demo",
    permissions: ["read:operational"],
  },
  security_reviewer: {
    actorId: "security-demo",
    permissions: [
      "read:operational",
      "read:security_events",
      "read:redacted_audit",
      "ledger:verify",
      "notifications:test",
    ],
  },
};

export function mockSwitchRole(role: Role): AuthSwitchRoleResponseDto {
  const meta = ROLE_ACTORS[role];
  return {
    actor_id: meta.actorId,
    role,
    token: `mock-jwt-${role}-${meta.actorId}`,
    permissions: meta.permissions,
  };
}

export const MOCK_SERVICES: ServiceDto[] = [
  {
    id: "gateway-edge",
    name: "Gateway Edge",
    owning_team: "TEAM-EDGE",
    on_edge_path: true,
    dependencies: ["payments-api"],
    control_plane_objects: ["VirtualService/gateway-edge"],
  },
  {
    id: "payments-api",
    name: "Payments API",
    owning_team: "TEAM-PAYMENTS",
    on_edge_path: true,
    dependencies: ["ledger-service", "kyc-service", "fx-rates-service"],
    control_plane_objects: ["Deployment/payments-api", "Rollout/payments-api"],
  },
  {
    id: "ledger-service",
    name: "Ledger Service",
    owning_team: "TEAM-LEDGER",
    on_edge_path: true,
    dependencies: [],
    control_plane_objects: ["DestinationRule/ledger-service"],
  },
  {
    id: "fx-rates-service",
    name: "FX Rates Service",
    owning_team: "TEAM-FX",
    on_edge_path: true,
    dependencies: [],
    control_plane_objects: ["DestinationRule/fx-rates-service"],
  },
  {
    id: "fx-rates-cache",
    name: "FX Rates Cache",
    owning_team: "TEAM-FX",
    on_edge_path: false,
    dependencies: [],
    control_plane_objects: ["DestinationRule/fx-rates-cache"],
  },
];

export const MOCK_SLOS: SloDto[] = [
  {
    id: "slo-payments-api",
    service: "payments-api",
    objective: "0.999",
    window_days: 30,
    exclusions: [],
    page_burn_rate: "14.4",
    page_windows: [60, 5],
    latency_target_ms: 500,
    low_traffic_min_requests: 100,
    strategy: "occurrences",
    current_evaluation: {
      numerator_success: 25740,
      denominator_eligible: 30000,
      raw_total: 30000,
      sli_value: "0.858",
      error_budget_remaining: "0.9836",
      error_budget_consumed: "0.0164",
      excluded_counts: {},
      counterfactual_sli: {},
      tier_evaluations: [
        {
          tier: 1,
          name: "critical_page",
          long_burn_rate: "11.8",
          short_burn_rate: "142.0",
          threshold: "14.4",
          firing: false,
        },
      ],
      coverage: "1.0",
      low_traffic_triggered: false,
    },
  },
];

export const MOCK_INCIDENTS: IncidentSummaryDto[] = [
  {
    id: "INC-001",
    service: "payments-api",
    summary: "Synthetic demo: 503 UO overflow on ledger-service",
    severity: "SEV-1",
    severity_reason: "Edge SLO burn threshold crossed",
    status: "ATTRIBUTED",
    decision_state: "UNCONFIRMED",
    attributed_cause: {
      object_kind: "DestinationRule",
      object_name: "ledger-service",
      field: "trafficPolicy.connectionPool.http.http1MaxPendingRequests",
      previous_value: "1024",
      current_value: "10",
      change_event: "a41f9c2",
      actor: "sre-demo",
      ruled_out: ["ledger-service pod failure: all 8 replicas Ready"],
      evidence_ids: ["MET-A1", "LOG-A1", "SPN-A1"],
      missing_evidence: [],
      needs_review: false,
    },
    blast_radius: null,
    error_budget_consumed: "0.0164",
    error_budget_remaining: "0.9836",
    created_at: "2026-12-02T20:00:00Z",
    updated_at: "2026-12-02T20:05:00Z",
  },
];

export const MOCK_OBSERVATIONS: ObservationsDto = {
  requests: [],
  metrics: [],
  logs: [],
  spans: [],
  query_records: [],
  gaps: [],
};

export const MOCK_HISTORY: HistoryEventDto[] = [
  {
    id: "EVT-001",
    entity_id: "INC-001",
    event_type: "incident_detected",
    stage: "observe",
    actor: "system",
    role: "sre",
    timestamp: "2026-12-02T20:01:00Z",
    note: "Detected 503 UO spike on payments-api (synthetic demo data)",
    before_value: null,
    after_value: { status: "DETECTED" },
    evidence_ids: ["MET-A1"],
  },
];

export function mockIncidentDetail(id: string): IncidentDetailDto | null {
  const found = MOCK_INCIDENTS.find((i) => i.id === id);
  if (!found) {
    return null;
  }
  return {
    incident: found,
    indicator: MOCK_SLOS[0].current_evaluation,
    attribution: found.attributed_cause,
    evidence_links: [],
    query_records: [],
    blast_radius: found.blast_radius,
    plans: [],
    approvals: [],
    verifications: [],
    trajectory: [],
    history: MOCK_HISTORY,
  };
}

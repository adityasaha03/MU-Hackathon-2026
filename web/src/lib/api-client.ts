import type {
  AgentControlRequestDto,
  AgentControlResponseDto,
  AlertsResponseDto,
  ApiErrorBody,
  AuthSwitchRoleResponseDto,
  CalibrationResponseDto,
  CloseIncidentRequestDto,
  CloseIncidentResponseDto,
  CreatePlanRequestDto,
  CreatePlanResponseDto,
  EventsStreamResponseDto,
  ExecuteActionRequestDto,
  ExecuteActionResponseDto,
  HistoryEventDto,
  IncidentDetailDto,
  IncidentsQueryParams,
  IncidentSummaryDto,
  NotificationDto,
  ObservationsDto,
  ObservationsQueryParams,
  PatchIncidentRequestDto,
  PostIncidentReviewDto,
  ReplayRequestDto,
  ReplayResponseDto,
  RevisionsQueryParams,
  Role,
  ServiceDto,
  SloDto,
  SubmitApprovalRequestDto,
  SubmitApprovalResponseDto,
  SubmitAttributionRequestDto,
  SubmitAttributionResponseDto,
  SubmitVerificationRequestDto,
  SubmitVerificationResponseDto,
  UpdateSloRequestDto,
} from "./contracts";
import {
  MOCK_HISTORY,
  MOCK_INCIDENTS,
  MOCK_OBSERVATIONS,
  MOCK_SERVICES,
  MOCK_SLOS,
  mockIncidentDetail,
  mockSwitchRole,
} from "./mock-data";

export class ApiError extends Error {
  public readonly status: number;
  public readonly body: ApiErrorBody;

  constructor(status: number, body: ApiErrorBody) {
    super(body.message);
    this.status = status;
    this.body = body;
  }
}

const metaEnv = (import.meta as unknown as { env?: Record<string, string | undefined> }).env ?? {};
let mockOverride: boolean | null = null;
export function setUseMocks(enabled: boolean): void {
  mockOverride = enabled;
}
function isMockMode(): boolean {
  if (mockOverride !== null) return mockOverride;
  return (metaEnv.VITE_USE_MOCKS ?? "false") === "true";
}
const BASE_URL = (metaEnv.VITE_API_BASE_URL ?? "http://localhost:8000").replace(/\/$/, "");

let activeToken: string | null = null;

export function setAuthToken(token: string | null): void {
  activeToken = token;
}

export function getAuthToken(): string | null {
  return activeToken;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers as Record<string, string> | undefined),
  };
  if (activeToken) {
    headers.Authorization = `Bearer ${activeToken}`;
  }
  const res = await fetch(`${BASE_URL}${path}`, { ...init, headers });
  if (!res.ok) {
    let parsed: ApiErrorBody = {
      error: res.status === 503 ? "DEPENDENCY_UNAVAILABLE" : "INVALID_INPUT",
      message: `HTTP ${res.status}`,
      detail: res.statusText || "Request failed",
    };
    try {
      const json = (await res.json()) as Partial<ApiErrorBody>;
      if (json.error && json.message && json.detail) {
        parsed = json as ApiErrorBody;
      }
    } catch {
      // Keep fallback ApiErrorBody
    }
    throw new ApiError(res.status, parsed);
  }
  return (await res.json()) as T;
}

function buildQueryString(params?: object): string {
  if (!params) return "";
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") {
      search.set(k, String(v));
    }
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

export const apiClient = {
  async switchRole(role: Role): Promise<AuthSwitchRoleResponseDto> {
    if (isMockMode()) {
      const res = mockSwitchRole(role);
      setAuthToken(res.token);
      return res;
    }
    const res = await requestJson<AuthSwitchRoleResponseDto>("/auth/switch-role", {
      method: "POST",
      body: JSON.stringify({ role }),
    });
    setAuthToken(res.token);
    return res;
  },

  async getServices(): Promise<ServiceDto[]> {
    if (isMockMode()) return MOCK_SERVICES;
    return requestJson<ServiceDto[]>("/services");
  },

  async getSlo(): Promise<SloDto[]> {
    if (isMockMode()) return MOCK_SLOS;
    return requestJson<SloDto[]>("/slo");
  },

  async updateSlo(service: string, payload: UpdateSloRequestDto): Promise<SloDto> {
    if (isMockMode()) {
      const idx = MOCK_SLOS.findIndex((s) => s.service === service);
      const existing = idx >= 0 ? MOCK_SLOS[idx] : MOCK_SLOS[0];
      const updatedExclusions = existing.exclusions.map((ex) => {
        const match = payload.exclusions.find((p) => p.id === ex.id);
        return match ? { ...ex, enabled: match.enabled } : ex;
      });
      const updated: SloDto = {
        ...existing,
        objective: payload.objective,
        window_days: payload.window_days,
        latency_target_ms: payload.latency_target_ms,
        strategy: payload.strategy,
        exclusions: updatedExclusions,
      };
      if (idx >= 0) {
        MOCK_SLOS[idx] = updated;
      }
      return updated;
    }
    return requestJson<SloDto>(`/slo/${encodeURIComponent(service)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  async getObservations(params?: ObservationsQueryParams): Promise<ObservationsDto> {
    if (isMockMode()) return MOCK_OBSERVATIONS;
    return requestJson<ObservationsDto>(`/observations${buildQueryString(params)}`);
  },

  async getIncidents(params?: IncidentsQueryParams): Promise<IncidentSummaryDto[]> {
    if (isMockMode()) return MOCK_INCIDENTS;
    return requestJson<IncidentSummaryDto[]>(`/incidents${buildQueryString(params)}`);
  },

  async getIncident(id: string): Promise<IncidentDetailDto> {
    if (isMockMode()) {
      const detail = mockIncidentDetail(id);
      if (!detail) {
        throw new ApiError(404, {
          error: "NOT_FOUND",
          message: `Incident ${id} not found`,
          detail: "Verify incident ID",
        });
      }
      return detail;
    }
    return requestJson<IncidentDetailDto>(`/incidents/${encodeURIComponent(id)}`);
  },

  async submitAttribution(
    incidentId: string,
    payload: SubmitAttributionRequestDto,
  ): Promise<SubmitAttributionResponseDto> {
    if (isMockMode()) {
      return {
        incident_id: incidentId,
        status: payload.action === "decline" ? "NEEDS_REVIEW" : "ATTRIBUTED",
        decision_state: payload.action === "decline" ? "DECLINED" : "CONFIRMED",
        attribution: null,
        event_id: "EVT-MOCK-ATTR",
      };
    }
    return requestJson<SubmitAttributionResponseDto>(
      `/incidents/${encodeURIComponent(incidentId)}/attribution`,
      { method: "POST", body: JSON.stringify(payload) },
    );
  },

  async patchIncident(
    incidentId: string,
    payload: PatchIncidentRequestDto,
  ): Promise<IncidentSummaryDto> {
    if (isMockMode()) {
      const found = MOCK_INCIDENTS.find((i) => i.id === incidentId) ?? MOCK_INCIDENTS[0];
      return {
        ...found,
        severity: payload.severity ?? found.severity,
        severity_reason: payload.severity_reason ?? found.severity_reason,
        status: payload.status ?? found.status,
      };
    }
    return requestJson<IncidentSummaryDto>(`/incidents/${encodeURIComponent(incidentId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  async createPlan(
    incidentId: string,
    payload: CreatePlanRequestDto,
  ): Promise<CreatePlanResponseDto> {
    if (isMockMode()) {
      return {
        plan_id: "PLAN-MOCK-001",
        incident_id: incidentId,
        status: "PROPOSED",
        actions: payload.actions,
        safety_gate_results: [],
        requires_approval: true,
      };
    }
    return requestJson<CreatePlanResponseDto>(
      `/incidents/${encodeURIComponent(incidentId)}/plans`,
      { method: "POST", body: JSON.stringify(payload) },
    );
  },

  async submitApproval(
    incidentId: string,
    payload: SubmitApprovalRequestDto,
  ): Promise<SubmitApprovalResponseDto> {
    if (isMockMode()) {
      return {
        plan_id: payload.plan_id,
        approval_state: payload.decision,
        incident_status: payload.decision === "escalated" ? "ESCALATED" : "EXECUTING",
        event_id: "EVT-MOCK-APR",
      };
    }
    return requestJson<SubmitApprovalResponseDto>(
      `/incidents/${encodeURIComponent(incidentId)}/approvals`,
      { method: "POST", body: JSON.stringify(payload) },
    );
  },

  async submitVerification(
    incidentId: string,
    payload: SubmitVerificationRequestDto,
  ): Promise<SubmitVerificationResponseDto> {
    if (isMockMode()) {
      return {
        incident_id: incidentId,
        status: payload.cause_removed && payload.symptom_resolved ? "VERIFYING" : "PLANNING",
        cause_removed: payload.cause_removed,
        symptom_resolved: payload.symptom_resolved,
        metastable_storm_detected: false,
        event_id: "EVT-MOCK-VER",
      };
    }
    return requestJson<SubmitVerificationResponseDto>(
      `/incidents/${encodeURIComponent(incidentId)}/verification`,
      { method: "POST", body: JSON.stringify(payload) },
    );
  },

  async closeIncident(
    incidentId: string,
    payload: CloseIncidentRequestDto,
  ): Promise<CloseIncidentResponseDto> {
    if (isMockMode()) {
      return {
        incident_id: incidentId,
        status: "RESOLVED",
        event_id: "EVT-MOCK-CLOSE",
      };
    }
    return requestJson<CloseIncidentResponseDto>(
      `/incidents/${encodeURIComponent(incidentId)}/closure`,
      { method: "POST", body: JSON.stringify(payload) },
    );
  },

  async getRevisions(
    params?: RevisionsQueryParams,
  ): Promise<{ revisions: Array<Record<string, unknown>>; sources_searched: string[] }> {
    if (isMockMode()) {
      return {
        revisions: [],
        sources_searched: ["git", "gitops", "k8s_audit", "feature_flag"],
      };
    }
    return requestJson<{ revisions: Array<Record<string, unknown>>; sources_searched: string[] }>(
      `/revisions${buildQueryString(params)}`,
    );
  },

  async getHistory(entityId: string): Promise<HistoryEventDto[]> {
    if (isMockMode()) return MOCK_HISTORY;
    return requestJson<HistoryEventDto[]>(`/history/${encodeURIComponent(entityId)}`);
  },

  async executeAction(
    incidentId: string,
    payload: ExecuteActionRequestDto,
  ): Promise<ExecuteActionResponseDto> {
    if (isMockMode()) {
      return {
        action_id: payload.action_id,
        idempotency_key: payload.idempotency_key,
        status: "QUEUED",
        replayed: false,
        outbox_job_id: "JOB-MOCK-001",
      };
    }
    return requestJson<ExecuteActionResponseDto>(
      `/incidents/${encodeURIComponent(incidentId)}/actions`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  async agentControl(payload: AgentControlRequestDto): Promise<AgentControlResponseDto> {
    if (isMockMode()) {
      const isKill = payload.command === "kill_switch";
      return {
        incident_id: payload.incident_id ?? null,
        autonomy_level: isKill ? "L0" : (payload.autonomy_level ?? "L1"),
        kill_switch_active: isKill,
        command: payload.command,
        event_id: "EVT-MOCK-CTRL",
      };
    }
    return requestJson<AgentControlResponseDto>("/agent/control", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async getAlerts(): Promise<AlertsResponseDto> {
    if (isMockMode()) {
      return {
        platform_slo_healthy: true,
        dead_mans_switch_ok: true,
        degraded_flags: [],
        alerts: [
          {
            id: "ALT-01",
            alert_name: "burn_threshold",
            state: "CLEARED",
            condition_detail: "Tier 1 1h+5m burn rate < 14.4x",
            fired_at: "2026-12-02T20:00:00Z",
            cleared_at: "2026-12-02T20:10:00Z",
          },
          {
            id: "ALT-02",
            alert_name: "worker_stall_queue_age",
            state: "CLEARED",
            condition_detail: "Oldest outbox job age 0s (< 60s)",
            fired_at: "2026-12-02T19:00:00Z",
            cleared_at: "2026-12-02T19:02:00Z",
          },
          {
            id: "ALT-03",
            alert_name: "self_heal_conflict",
            state: "FIRING",
            condition_detail: "ArgoCD owns DestinationRule/ledger-service",
            fired_at: "2026-12-02T20:02:00Z",
            cleared_at: null,
          },
        ],
      };
    }
    return requestJson<AlertsResponseDto>("/alerts");
  },

  async getLearningCalibration(): Promise<CalibrationResponseDto> {
    if (isMockMode()) {
      return {
        metrics: [
          { name: "attribution_precision", numerator: 8, denominator: 9, value: "0.8889" },
          { name: "correct_abstention_rate", numerator: 3, denominator: 3, value: "1.0000" },
          { name: "evidence_path_validity", numerator: 12, denominator: 12, value: "1.0000" },
        ],
        corrections: [
          {
            id: "COR-001",
            incident_id: "INC-001",
            service_id: "ledger-service",
            failure_mechanism: "connection_pool_overflow",
            rationale: "Operator confirmed http1MaxPendingRequests over maxConnections",
            actor: "sre-demo",
            created_at: "2026-12-02T20:06:00Z",
          },
        ],
      };
    }
    return requestJson<CalibrationResponseDto>("/learning/calibration");
  },

  async generatePostIncidentReview(incidentId: string): Promise<PostIncidentReviewDto> {
    if (isMockMode()) {
      return {
        incident_id: incidentId,
        summary: `Post-Incident Review for ${incidentId}`,
        timeline_count: 4,
        generated_at: "2026-12-02T20:15:00Z",
        markdown: `# PIR: ${incidentId}\n- Root cause: DestinationRule/ledger-service\n- Verified recovery.`,
      };
    }
    return requestJson<PostIncidentReviewDto>(
      `/incidents/${encodeURIComponent(incidentId)}/post-incident-review`,
      { method: "POST" },
    );
  },

  async replayScenario(payload: ReplayRequestDto): Promise<ReplayResponseDto> {
    if (isMockMode()) {
      const suffix = Math.random().toString(16).slice(2, 8).toUpperCase();
      return {
        run_id: `RUN-${payload.scenario_id}-${suffix}`,
        scenario_id: payload.scenario_id,
        mode: payload.mode,
        reasoning_adapter: payload.reasoning_adapter ?? "rules",
        incident_id: `INC-${suffix}`,
        event_id: `EVT-${suffix}`,
      };
    }
    return requestJson<ReplayResponseDto>("/replay", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async getEventsAfter(afterSeq = 0): Promise<EventsStreamResponseDto> {
    if (isMockMode()) {
      return { events: [], last_seq: afterSeq };
    }
    return requestJson<EventsStreamResponseDto>(`/events?after=${afterSeq}`);
  },

  async getNotifications(): Promise<NotificationDto[]> {
    if (isMockMode()) {
      return [
        {
          notification_id: "NTF-001",
          event_id: "EVT-001",
          kind: "incident_detected",
          recipient: "sre-oncall",
          state: "SENT",
          channel: "in_app",
          created_at: "2026-12-02T20:01:00Z",
        },
      ];
    }
    return requestJson<NotificationDto[]>("/notifications");
  },

  async sendTestNotification(): Promise<{ status: string; detail: string }> {
    if (isMockMode()) {
      return { status: "SENT", detail: "Synthetic test notification queued in outbox." };
    }
    return requestJson<{ status: string; detail: string }>("/notifications/test", {
      method: "POST",
    });
  },

  async getExtensionPanel(path: string): Promise<Record<string, unknown>> {
    if (isMockMode()) {
      throw new ApiError(404, {
        error: "NOT_FOUND",
        message: "Extension disabled / pending",
        detail: "P1 extension flag is disabled in P0 mode.",
      });
    }
    return requestJson<Record<string, unknown>>(path);
  },

  async getSecurityEvents(): Promise<Array<Record<string, unknown>>> {
    if (isMockMode()) {
      return [
        {
          id: "SEC-001",
          rule_id: "E05A_DLP_ALLOW",
          actor: "sre-demo",
          stage: "attribute",
          destination_category: "hosted_llm",
          outcome: "ALLOWED",
          masked_detail: "Pseudonymized merchant_id before Gemini egress",
        },
      ];
    }
    return requestJson<Array<Record<string, unknown>>>("/security/events");
  },
};

import type {
  ApiErrorBody,
  AuthSwitchRoleResponseDto,
  ExecuteActionRequestDto,
  ExecuteActionResponseDto,
  HistoryEventDto,
  IncidentDetailDto,
  IncidentSummaryDto,
  ObservationsDto,
  Role,
  ServiceDto,
  SloDto,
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
const USE_MOCKS = (metaEnv.VITE_USE_MOCKS ?? "true") === "true";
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

export const apiClient = {
  async switchRole(role: Role): Promise<AuthSwitchRoleResponseDto> {
    if (USE_MOCKS) {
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
    if (USE_MOCKS) return MOCK_SERVICES;
    return requestJson<ServiceDto[]>("/services");
  },

  async getSlo(): Promise<SloDto[]> {
    if (USE_MOCKS) return MOCK_SLOS;
    return requestJson<SloDto[]>("/slo");
  },

  async getObservations(): Promise<ObservationsDto> {
    if (USE_MOCKS) return MOCK_OBSERVATIONS;
    return requestJson<ObservationsDto>("/observations");
  },

  async getIncidents(): Promise<IncidentSummaryDto[]> {
    if (USE_MOCKS) return MOCK_INCIDENTS;
    return requestJson<IncidentSummaryDto[]>("/incidents");
  },

  async getIncident(id: string): Promise<IncidentDetailDto> {
    if (USE_MOCKS) {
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

  async getRevisions(): Promise<{ revisions: Array<Record<string, unknown>>; sources_searched: string[] }> {
    if (USE_MOCKS) {
      return {
        revisions: [],
        sources_searched: ["git", "gitops", "k8s_audit", "feature_flag"],
      };
    }
    return requestJson<{ revisions: Array<Record<string, unknown>>; sources_searched: string[] }>(
      "/revisions",
    );
  },

  async getHistory(entityId: string): Promise<HistoryEventDto[]> {
    if (USE_MOCKS) return MOCK_HISTORY;
    return requestJson<HistoryEventDto[]>(`/history/${encodeURIComponent(entityId)}`);
  },

  async executeAction(
    incidentId: string,
    payload: ExecuteActionRequestDto,
  ): Promise<ExecuteActionResponseDto> {
    if (USE_MOCKS) {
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
};

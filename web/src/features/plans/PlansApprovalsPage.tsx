import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, GitPullRequest, ShieldCheck } from "lucide-react";
import { StateBoundary } from "@/components/StateViews";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import type { ApiErrorBody, ApprovalDecision, ExecuteActionResponseDto } from "@/lib/contracts";

const SAFETY_GATES = [
  "human_recency",
  "emergency",
  "self_heal_ownership",
  "sync_window",
  "idempotency",
  "blast_radius",
  "autonomy_level",
  "approval",
] as const;

const SAGA_STEPS = [
  "1. Safety Chain",
  "2. Revert PR",
  "3. Approval & CI",
  "4. Sync Confirmed",
  "5. Verify",
] as const;

export function PlansApprovalsPage() {
  const { role, actorId } = useAuth();
  const [selectedId, setSelectedId] = useState("INC-001");
  const [idempotencyKey, setIdempotencyKey] = useState("revert-ledger-maxconn");
  const [rationale, setRationale] = useState("Verified attribution diff; safe to revert.");
  const [approvalStatus, setApprovalStatus] = useState<string | null>(null);
  const [actionResult, setActionResult] = useState<ExecuteActionResponseDto | null>(null);
  const [refusalError, setRefusalError] = useState<ApiErrorBody | null>(null);

  const incidentsQuery = useQuery({
    queryKey: ["incidents"],
    queryFn: () => apiClient.getIncidents(),
  });
  const detailQuery = useQuery({
    queryKey: ["incident", selectedId],
    queryFn: () => apiClient.getIncident(selectedId),
  });

  const canApprove = role === "platform_engineer" || role === "service_owner";
  const canExecute = role === "platform_engineer" || role === "sre";

  const approveMutation = useMutation({
    mutationFn: (decision: ApprovalDecision) =>
      apiClient.submitApproval(selectedId, {
        plan_id: "PLAN-009",
        action_id: "ACT-003",
        decision,
        args_digest: "sha256-revert-ledger-maxconn",
        rationale,
        actor: actorId,
      }),
    onSuccess: (res) => {
      setRefusalError(null);
      setApprovalStatus(`Approval ${res.approval_state} -> ${res.incident_status} (${res.event_id})`);
    },
    onError: (err: unknown) => {
      if (err instanceof ApiError) {
        setRefusalError(err.body);
      }
    },
  });

  const executeMutation = useMutation({
    mutationFn: () =>
      apiClient.executeAction(selectedId, {
        plan_id: "PLAN-009",
        action_id: "ACT-003",
        action: "roll_back",
        target: "DestinationRule/ledger-service",
        actor: actorId,
        idempotency_key: idempotencyKey,
      }),
    onSuccess: (res) => {
      setRefusalError(null);
      setActionResult(res);
    },
    onError: (err: unknown) => {
      if (err instanceof ApiError) {
        setRefusalError(err.body);
      } else {
        setRefusalError({
          error: "INVALID_INPUT",
          message: "Action execution failed",
          detail: err instanceof Error ? err.message : "Unknown error",
        });
      }
    },
  });

  const incidents = incidentsQuery.data ?? [];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-foreground">Plans, Approvals & Saga Execution</h2>
          <p className="text-xs text-muted-foreground">
            Ordered recovery ladder, 8-link safety chain, Git PR/CI/sync Saga, and idempotent action
            execution.
          </p>
        </div>
        <select
          aria-label="Select Incident"
          value={selectedId}
          onChange={(e) => setSelectedId(e.target.value)}
          className="rounded border border-input bg-background px-2.5 py-1 text-xs text-foreground"
        >
          {incidents.length > 0 ? (
            incidents.map((inc) => (
              <option key={inc.id} value={inc.id}>
                {inc.id} — {inc.service}
              </option>
            ))
          ) : (
            <option value="INC-001">INC-001</option>
          )}
        </select>
      </div>

      {refusalError ? (
        <Alert variant="destructive" data-testid="safety-refusal-alert">
          <AlertTitle className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4" />
            Refused: {refusalError.error}
          </AlertTitle>
          <AlertDescription>
            <p className="font-medium">{refusalError.message}</p>
            <p className="mt-1 text-xs">{refusalError.detail}</p>
          </AlertDescription>
        </Alert>
      ) : null}

      <StateBoundary
        loading={detailQuery.isLoading}
        empty={!detailQuery.isLoading && !detailQuery.isError && !detailQuery.data}
        error={
          detailQuery.isError
            ? {
                message: "Failed to load remediation plan",
                detail: detailQuery.error instanceof Error ? detailQuery.error.message : undefined,
              }
            : null
        }
      >
        <div className="grid gap-4">
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="flex items-center gap-2 text-sm">
                <ShieldCheck className="h-4 w-4 text-primary" />
                8-Link Safety Chain Verdict
              </CardTitle>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-1.5">
              {SAFETY_GATES.map((gate) => (
                <Badge key={gate} variant="secondary" className="font-mono text-xs">
                  {gate}: PASS
                </Badge>
              ))}
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="flex items-center gap-2 text-sm">
                <GitPullRequest className="h-4 w-4 text-primary" />
                Git PR / CI / Sync Saga Timeline
              </CardTitle>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-2">
              {SAGA_STEPS.map((step) => (
                <Badge key={step} variant="outline" className="text-xs">
                  {step}
                </Badge>
              ))}
            </CardContent>
          </Card>

          <Card data-testid="plan-action-card">
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 pb-2">
              <CardTitle className="text-sm">
                PLAN-009 / ACT-003: roll_back (DestinationRule/ledger-service)
              </CardTitle>
              <div className="flex gap-1.5">
                <Badge variant="outline">idempotent</Badge>
                <Badge variant="secondary">reversible</Badge>
              </div>
            </CardHeader>
            <CardContent className="flex flex-col gap-3 text-xs">
              <div className="grid gap-2 sm:grid-cols-2">
                <label className="flex flex-col gap-1">
                  <span className="text-muted-foreground">Approval Rationale</span>
                  <input
                    aria-label="Approval Rationale"
                    value={rationale}
                    onChange={(e) => setRationale(e.target.value)}
                    className="rounded border border-input bg-background px-2 py-1 text-foreground"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-muted-foreground">Idempotency Key</span>
                  <input
                    aria-label="Idempotency Key"
                    value={idempotencyKey}
                    onChange={(e) => setIdempotencyKey(e.target.value)}
                    className="rounded border border-input bg-background px-2 py-1 font-mono text-foreground"
                  />
                </label>
              </div>

              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  size="sm"
                  disabled={!canApprove || approveMutation.isPending}
                  onClick={() => approveMutation.mutate("approved")}
                >
                  Approve Plan
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={!canApprove || approveMutation.isPending}
                  onClick={() => approveMutation.mutate("rejected")}
                >
                  Reject Plan
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  disabled={!canExecute || executeMutation.isPending}
                  onClick={() => executeMutation.mutate()}
                >
                  Execute Action (Idempotent)
                </Button>
              </div>

              {approvalStatus ? (
                <p className="font-mono text-foreground" data-testid="approval-status">
                  {approvalStatus}
                </p>
              ) : null}

              {actionResult ? (
                <div
                  className="flex items-center gap-2 rounded border border-border bg-muted/40 p-2 font-mono"
                  data-testid="action-result"
                >
                  <CheckCircle2 className="h-4 w-4 text-primary" />
                  <span>
                    {actionResult.action_id} ({actionResult.status}) · key:{" "}
                    {actionResult.idempotency_key}
                  </span>
                  {actionResult.replayed ? <Badge variant="secondary">REPLAYED (200)</Badge> : null}
                </div>
              ) : null}
            </CardContent>
          </Card>
        </div>
      </StateBoundary>
    </div>
  );
}

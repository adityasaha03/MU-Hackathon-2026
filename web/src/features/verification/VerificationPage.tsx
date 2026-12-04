import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2 } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import type { ApiErrorBody } from "@/lib/contracts";

export function VerificationPage() {
  const { role, actorId } = useAuth();
  const [incidentId] = useState("INC-001");
  const [causeRemoved, setCauseRemoved] = useState(true);
  const [symptomResolved, setSymptomResolved] = useState(false);
  const [holdSeconds, setHoldSeconds] = useState("120");
  const [coveragePct, setCoveragePct] = useState("98.5");
  const [beforeSli, setBeforeSli] = useState("0.858");
  const [afterSli, setAfterSli] = useState("0.912");
  const [recoverySummary, setRecoverySummary] = useState(
    "Reverted DestinationRule maxConnections to 200 and verified SLI recovery.",
  );
  const [verificationMsg, setVerificationMsg] = useState<string | null>(null);
  const [closureMsg, setClosureMsg] = useState<string | null>(null);
  const [errorBody, setErrorBody] = useState<ApiErrorBody | null>(null);

  const canVerify = role === "sre" || role === "platform_engineer";
  const metastableStorm = causeRemoved && !symptomResolved;

  const verifyMutation = useMutation({
    mutationFn: () =>
      apiClient.submitVerification(incidentId, {
        cause_removed: causeRemoved,
        symptom_resolved: symptomResolved,
        hold_seconds: Number(holdSeconds),
        coverage_pct: Number(coveragePct),
        before_sli: Number(beforeSli),
        after_sli: Number(afterSli),
        actor: actorId,
      }),
    onSuccess: (res) => {
      setErrorBody(null);
      setVerificationMsg(
        `Verification recorded: status=${res.status}, cause_removed=${String(res.cause_removed)}, symptom_resolved=${String(res.symptom_resolved)}`,
      );
    },
    onError: (err: unknown) => {
      if (err instanceof ApiError) setErrorBody(err.body);
    },
  });

  const closureMutation = useMutation({
    mutationFn: () =>
      apiClient.closeIncident(incidentId, {
        actor: actorId,
        note: recoverySummary,
      }),
    onSuccess: (res) => {
      setErrorBody(null);
      setClosureMsg(`Incident ${res.incident_id} -> ${res.status} (${res.event_id})`);
    },
    onError: (err: unknown) => {
      if (err instanceof ApiError) setErrorBody(err.body);
    },
  });

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h2 className="text-lg font-semibold text-foreground">Verification & Closure</h2>
        <p className="text-xs text-muted-foreground">
          Independent cause_removed vs symptom_resolved verification (R12) and human-only RESOLVED
          closure (R6).
        </p>
      </div>

      {metastableStorm ? (
        <Alert variant="destructive" data-testid="metastable-storm-alert">
          <AlertTitle className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4" />
            Case M: Metastable Retry Storm Detected
          </AlertTitle>
          <AlertDescription>
            cause_removed=true while symptom_resolved=false. Proposing held load-shedding step
            instead of infinite rollback loop.
          </AlertDescription>
        </Alert>
      ) : null}

      {errorBody ? (
        <Alert variant="destructive" data-testid="closure-refusal-alert">
          <AlertTitle>{errorBody.error}</AlertTitle>
          <AlertDescription>
            {errorBody.message} — {errorBody.detail}
          </AlertDescription>
        </Alert>
      ) : null}

      <Card>
        <CardHeader className="flex flex-row items-center justify-between pb-2">
          <CardTitle className="text-sm">Independent Verification Booleans ({incidentId})</CardTitle>
          <div className="flex gap-1.5">
            <Badge variant={causeRemoved ? "default" : "secondary"}>
              cause_removed: {String(causeRemoved)}
            </Badge>
            <Badge variant={symptomResolved ? "default" : "destructive"}>
              symptom_resolved: {String(symptomResolved)}
            </Badge>
          </div>
        </CardHeader>
        <CardContent className="grid gap-3 text-xs">
          <div className="flex flex-wrap gap-4">
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={causeRemoved}
                onChange={(e) => setCauseRemoved(e.target.checked)}
              />
              <span>cause_removed</span>
            </label>
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={symptomResolved}
                onChange={(e) => setSymptomResolved(e.target.checked)}
              />
              <span>symptom_resolved</span>
            </label>
          </div>

          <div className="grid gap-2 sm:grid-cols-4">
            <label className="flex flex-col gap-1">
              <span className="text-muted-foreground">Hold (sec)</span>
              <input
                value={holdSeconds}
                onChange={(e) => setHoldSeconds(e.target.value)}
                className="rounded border border-input bg-background px-2 py-1 text-foreground"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-muted-foreground">Coverage (%)</span>
              <input
                value={coveragePct}
                onChange={(e) => setCoveragePct(e.target.value)}
                className="rounded border border-input bg-background px-2 py-1 text-foreground"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-muted-foreground">Before SLI</span>
              <input
                value={beforeSli}
                onChange={(e) => setBeforeSli(e.target.value)}
                className="rounded border border-input bg-background px-2 py-1 text-foreground"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-muted-foreground">After SLI</span>
              <input
                value={afterSli}
                onChange={(e) => setAfterSli(e.target.value)}
                className="rounded border border-input bg-background px-2 py-1 text-foreground"
              />
            </label>
          </div>

          <label className="flex flex-col gap-1">
            <span className="text-muted-foreground">Recovery Summary</span>
            <input
              value={recoverySummary}
              onChange={(e) => setRecoverySummary(e.target.value)}
              className="rounded border border-input bg-background px-2 py-1 text-foreground"
            />
          </label>

          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              size="sm"
              disabled={!canVerify || verifyMutation.isPending}
              onClick={() => verifyMutation.mutate()}
            >
              Record Verification
            </Button>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              disabled={!canVerify || !causeRemoved || !symptomResolved || closureMutation.isPending}
              onClick={() => closureMutation.mutate()}
            >
              Close Incident (RESOLVED)
            </Button>
          </div>

          {verificationMsg ? (
            <p className="font-mono text-foreground" data-testid="verification-msg">
              {verificationMsg}
            </p>
          ) : null}
          {closureMsg ? (
            <p
              className="flex items-center gap-1.5 font-mono text-foreground"
              data-testid="closure-msg"
            >
              <CheckCircle2 className="h-4 w-4 text-primary" />
              {closureMsg}
            </p>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}

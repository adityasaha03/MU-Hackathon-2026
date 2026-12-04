import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import type { AttributionDto, DecisionState, IncidentStatus } from "@/lib/contracts";

interface AttributionPanelProps {
  incidentId: string;
  attribution: AttributionDto | null;
  status: IncidentStatus;
  decisionState: DecisionState;
  onStatusUpdated: (nextStatus: IncidentStatus, nextDecision: DecisionState) => void;
}

const ATTRIBUTION_ROLES = new Set(["sre", "platform_engineer", "service_owner"]);

export function AttributionPanel({
  incidentId,
  attribution,
  status,
  decisionState,
  onStatusUpdated,
}: AttributionPanelProps) {
  const { role, actorId } = useAuth();
  const canMutate = ATTRIBUTION_ROLES.has(role);

  const [overrideKind, setOverrideKind] = useState(attribution?.object_kind ?? "DestinationRule");
  const [overrideName, setOverrideName] = useState(attribution?.object_name ?? "");
  const [overrideField, setOverrideField] = useState(attribution?.field ?? "");
  const [overridePrev, setOverridePrev] = useState(attribution?.previous_value ?? "");
  const [overrideCurr, setOverrideCurr] = useState(attribution?.current_value ?? "");
  const [overrideChange, setOverrideChange] = useState(attribution?.change_event ?? "");
  const [declineQuestion, setDeclineQuestion] = useState(
    "Provide missing trace/change evidence before remediation.",
  );
  const [feedback, setFeedback] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: (mode: "confirm" | "decline") =>
      mode === "decline"
        ? apiClient.submitAttribution(incidentId, {
            action: "decline",
            actor: actorId,
            missing_evidence: ["operator_requested_evidence"],
            question: declineQuestion,
          })
        : apiClient.submitAttribution(incidentId, {
            object_kind: overrideKind,
            object_name: overrideName,
            field: overrideField,
            previous_value: overridePrev,
            current_value: overrideCurr,
            change_event: overrideChange,
            actor: actorId,
            ruled_out: attribution?.ruled_out ?? [],
          }),
    onSuccess: (res) => {
      setFeedback(`Recorded (${res.status} / ${res.decision_state}) via ${res.event_id}`);
      onStatusUpdated(res.status, res.decision_state);
    },
    onError: (err: unknown) => {
      if (err instanceof ApiError) {
        setFeedback(`${err.body.error}: ${err.body.detail}`);
      } else {
        setFeedback("Failed to submit attribution decision.");
      }
    },
  });

  const handleConfirm = (e: FormEvent) => {
    e.preventDefault();
    if (!canMutate) return;
    mutation.mutate("confirm");
  };

  return (
    <Card data-testid="attribution-panel">
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 pb-3">
        <CardTitle className="text-base">Root-Cause Attribution</CardTitle>
        <div className="flex items-center gap-1.5">
          <Badge variant={status === "NEEDS_REVIEW" ? "destructive" : "outline"}>{status}</Badge>
          <Badge variant="secondary">{decisionState}</Badge>
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-4 text-xs">
        {attribution ? (
          <div className="grid gap-3 rounded border border-border bg-muted/40 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-mono font-semibold text-foreground">
                {attribution.object_kind}/{attribution.object_name}
              </span>
              <Badge variant="outline">change: {attribution.change_event || "none"}</Badge>
            </div>
            <div>
              <span className="text-muted-foreground">Field: </span>
              <span className="font-mono text-foreground">{attribution.field}</span>
            </div>
            <div className="flex flex-wrap items-center gap-2 font-mono">
              <span className="rounded bg-destructive/15 px-1.5 py-0.5 text-destructive">
                - {attribution.previous_value}
              </span>
              <span className="text-muted-foreground">-&gt;</span>
              <span className="rounded bg-primary/15 px-1.5 py-0.5 text-primary">
                + {attribution.current_value}
              </span>
            </div>

            <div>
              <p className="mb-1 font-medium text-muted-foreground">Ruled-out Alternatives:</p>
              <ul className="list-disc space-y-0.5 pl-4 text-foreground">
                {attribution.ruled_out.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>

            {attribution.needs_review || attribution.missing_evidence.length > 0 ? (
              <div className="rounded border border-destructive/40 bg-destructive/10 p-2 text-destructive">
                Missing evidence (NEEDS_REVIEW): {attribution.missing_evidence.join(", ")}
              </div>
            ) : null}
          </div>
        ) : (
          <p className="rounded border border-border bg-muted p-3 text-muted-foreground">
            No attribution proposed yet; manual review required.
          </p>
        )}

        <form onSubmit={handleConfirm} className="grid gap-2 border-t border-border pt-3 sm:grid-cols-3">
          <input
            aria-label="Object Kind"
            value={overrideKind}
            onChange={(e) => setOverrideKind(e.target.value)}
            disabled={!canMutate || mutation.isPending}
            placeholder="Object Kind"
            className="rounded border border-input bg-background px-2 py-1 text-foreground"
          />
          <input
            aria-label="Object Name"
            value={overrideName}
            onChange={(e) => setOverrideName(e.target.value)}
            disabled={!canMutate || mutation.isPending}
            placeholder="Object Name"
            className="rounded border border-input bg-background px-2 py-1 text-foreground"
          />
          <input
            aria-label="Change Event"
            value={overrideChange}
            onChange={(e) => setOverrideChange(e.target.value)}
            disabled={!canMutate || mutation.isPending}
            placeholder="Commit / Revision"
            className="rounded border border-input bg-background px-2 py-1 text-foreground"
          />
          <input
            aria-label="Field Path"
            value={overrideField}
            onChange={(e) => setOverrideField(e.target.value)}
            disabled={!canMutate || mutation.isPending}
            placeholder="Field Path"
            className="rounded border border-input bg-background px-2 py-1 text-foreground sm:col-span-3"
          />
          <input
            aria-label="Previous Value"
            value={overridePrev}
            onChange={(e) => setOverridePrev(e.target.value)}
            disabled={!canMutate || mutation.isPending}
            placeholder="Previous Value"
            className="rounded border border-input bg-background px-2 py-1 text-foreground"
          />
          <input
            aria-label="Current Value"
            value={overrideCurr}
            onChange={(e) => setOverrideCurr(e.target.value)}
            disabled={!canMutate || mutation.isPending}
            placeholder="Current Value"
            className="rounded border border-input bg-background px-2 py-1 text-foreground"
          />
          <input
            aria-label="Decline Question"
            value={declineQuestion}
            onChange={(e) => setDeclineQuestion(e.target.value)}
            disabled={!canMutate || mutation.isPending}
            placeholder="Reason if declining..."
            className="rounded border border-input bg-background px-2 py-1 text-foreground"
          />
          <div className="flex flex-wrap gap-2 sm:col-span-3">
            <Button type="submit" size="sm" disabled={!canMutate || mutation.isPending}>
              Confirm / Override Attribution
            </Button>
            <Button
              type="button"
              size="sm"
              variant="destructive"
              disabled={!canMutate || mutation.isPending}
              onClick={() => mutation.mutate("decline")}
            >
              Decline (NEEDS_REVIEW)
            </Button>
          </div>
          {!canMutate ? (
            <p className="text-muted-foreground sm:col-span-3">
              Read-only for role {role} (requires sre, platform_engineer, or service_owner).
            </p>
          ) : null}
          {feedback ? (
            <p className="font-mono text-foreground sm:col-span-3" data-testid="attribution-feedback">
              {feedback}
            </p>
          ) : null}
        </form>
      </CardContent>
    </Card>
  );
}

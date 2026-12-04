import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { StateBoundary } from "@/components/StateViews";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { AttributionPanel } from "@/features/incidents/AttributionPanel";
import { EvidenceTabs } from "@/features/incidents/EvidenceTabs";
import { apiClient } from "@/lib/api-client";
import type { DecisionState, IncidentStatus } from "@/lib/contracts";
import { formatBstTimestamp } from "@/lib/time";

export function IncidentDetailPage() {
  const { id = "INC-001" } = useParams<{ id: string }>();
  const [overrideState, setOverrideState] = useState<{
    status: IncidentStatus;
    decision: DecisionState;
  } | null>(null);

  const detailQuery = useQuery({
    queryKey: ["incident", id],
    queryFn: () => apiClient.getIncident(id),
  });
  const obsQuery = useQuery({
    queryKey: ["observations", id],
    queryFn: () => apiClient.getObservations(),
  });
  const revQuery = useQuery({
    queryKey: ["revisions", id],
    queryFn: () => apiClient.getRevisions(),
  });

  const detail = detailQuery.data;
  const activeStatus = overrideState?.status ?? detail?.incident.status ?? "DETECTED";
  const activeDecision =
    overrideState?.decision ?? detail?.incident.decision_state ?? "UNCONFIRMED";

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-2">
        <div>
          <Link to="/incidents" className="text-xs text-primary hover:underline">
            &lt;- Back to Incidents
          </Link>
          <h2 className="mt-1 text-lg font-semibold text-foreground">Incident {id}</h2>
        </div>
        {detail ? (
          <div className="flex items-center gap-2">
            <Badge variant={detail.incident.severity === "SEV-1" ? "destructive" : "secondary"}>
              {detail.incident.severity}
            </Badge>
            <Badge variant="outline">{activeStatus}</Badge>
          </div>
        ) : null}
      </div>

      <StateBoundary
        loading={detailQuery.isLoading}
        empty={!detailQuery.isLoading && !detailQuery.isError && !detail}
        error={
          detailQuery.isError
            ? {
                message: `Failed to load incident ${id}`,
                detail: detailQuery.error instanceof Error ? detailQuery.error.message : undefined,
              }
            : null
        }
      >
        {detail ? (
          <div className="grid gap-4">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">{detail.incident.summary}</CardTitle>
              </CardHeader>
              <CardContent className="grid gap-2 text-xs sm:grid-cols-3">
                <div>
                  <span className="text-muted-foreground">Service: </span>
                  <span className="font-mono text-foreground">{detail.incident.service}</span>
                </div>
                <div>
                  <span className="text-muted-foreground">Created (BST): </span>
                  <span className="font-mono text-foreground">
                    {formatBstTimestamp(detail.incident.created_at)}
                  </span>
                </div>
                <div>
                  <span className="text-muted-foreground">Error Budget: </span>
                  <span className="font-mono text-foreground">
                    {detail.incident.error_budget_consumed} consumed /{" "}
                    {detail.incident.error_budget_remaining} remaining
                  </span>
                </div>
              </CardContent>
            </Card>

            <AttributionPanel
              incidentId={detail.incident.id}
              attribution={detail.attribution}
              status={activeStatus}
              decisionState={activeDecision}
              onStatusUpdated={(nextStatus, nextDecision) =>
                setOverrideState({ status: nextStatus, decision: nextDecision })
              }
            />

            <EvidenceTabs
              observations={obsQuery.data}
              queryRecords={detail.query_records}
              gaps={obsQuery.data?.gaps ?? []}
              revisions={revQuery.data?.revisions ?? []}
              sourcesSearched={
                revQuery.data?.sources_searched ?? ["git", "gitops", "k8s_audit", "feature_flag"]
              }
            />

            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Append-Only Event History</CardTitle>
              </CardHeader>
              <CardContent className="grid gap-2 text-xs">
                {detail.history.map((evt) => (
                  <div
                    key={evt.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-muted/40 p-2"
                  >
                    <div>
                      <Badge variant="outline" className="mr-2 font-mono">
                        {evt.event_type}
                      </Badge>
                      <span className="text-foreground">{evt.note}</span>
                    </div>
                    <span className="font-mono text-muted-foreground">
                      {evt.actor} ({evt.role}) · {formatBstTimestamp(evt.timestamp)}
                    </span>
                  </div>
                ))}
              </CardContent>
            </Card>
          </div>
        ) : null}
      </StateBoundary>
    </div>
  );
}

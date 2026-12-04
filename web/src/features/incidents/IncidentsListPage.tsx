import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { StateBoundary } from "@/components/StateViews";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient } from "@/lib/api-client";
import type { IncidentStatus, Severity } from "@/lib/contracts";
import { formatBstTimestamp } from "@/lib/time";

const ALL_STATUSES: IncidentStatus[] = [
  "DETECTED",
  "ATTRIBUTING",
  "ATTRIBUTED",
  "NEEDS_REVIEW",
  "PLANNING",
  "AWAITING_APPROVAL",
  "EXECUTING",
  "VERIFYING",
  "RESOLVED",
  "ESCALATED",
];

const ALL_SEVERITIES: Severity[] = ["SEV-1", "SEV-2", "SEV-3", "UNATTRIBUTED"];

export function IncidentsListPage() {
  const [severityFilter, setSeverityFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [serviceFilter, setServiceFilter] = useState<string>("");

  const incidentsQuery = useQuery({
    queryKey: ["incidents", severityFilter, statusFilter, serviceFilter],
    queryFn: () =>
      apiClient.getIncidents({
        severity: severityFilter ? (severityFilter as Severity) : undefined,
        status: statusFilter ? (statusFilter as IncidentStatus) : undefined,
        service: serviceFilter || undefined,
      }),
  });

  const rawIncidents = incidentsQuery.data ?? [];
  const incidents = rawIncidents.filter((inc) => {
    if (severityFilter && inc.severity !== severityFilter) return false;
    if (statusFilter && inc.status !== statusFilter) return false;
    if (serviceFilter && !inc.service.toLowerCase().includes(serviceFilter.toLowerCase())) {
      return false;
    }
    return true;
  });

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-foreground">Incidents</h2>
          <p className="text-xs text-muted-foreground">
            10-status §9 lifecycle, impact-based severity, and BST (UTC+6) timestamps.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select
            aria-label="Filter by severity"
            value={severityFilter}
            onChange={(e) => setSeverityFilter(e.target.value)}
            className="rounded border border-input bg-background px-2 py-1 text-foreground"
          >
            <option value="">All Severities</option>
            {ALL_SEVERITIES.map((sev) => (
              <option key={sev} value={sev}>
                {sev}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded border border-input bg-background px-2 py-1 text-foreground"
          >
            <option value="">All Statuses</option>
            {ALL_STATUSES.map((st) => (
              <option key={st} value={st}>
                {st}
              </option>
            ))}
          </select>

          <input
            aria-label="Filter by service"
            type="text"
            placeholder="Service..."
            value={serviceFilter}
            onChange={(e) => setServiceFilter(e.target.value)}
            className="rounded border border-input bg-background px-2 py-1 text-foreground"
          />
        </div>
      </div>

      <StateBoundary
        loading={incidentsQuery.isLoading}
        empty={!incidentsQuery.isLoading && !incidentsQuery.isError && incidents.length === 0}
        error={
          incidentsQuery.isError
            ? {
                message: "Failed to load incidents",
                detail:
                  incidentsQuery.error instanceof Error ? incidentsQuery.error.message : undefined,
              }
            : null
        }
      >
        <div className="grid gap-3">
          {incidents.map((inc) => (
            <Card key={inc.id} data-testid={`incident-row-${inc.id}`}>
              <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 pb-2">
                <CardTitle className="flex items-center gap-2 text-sm">
                  <Link
                    to={`/incidents/${inc.id}`}
                    className="font-mono text-primary underline-offset-2 hover:underline"
                  >
                    {inc.id}
                  </Link>
                  <Badge variant={inc.severity === "SEV-1" ? "destructive" : "secondary"}>
                    {inc.severity}
                  </Badge>
                  <Badge variant="outline">{inc.status}</Badge>
                  <Badge variant="secondary">{inc.decision_state}</Badge>
                </CardTitle>
                <span className="font-mono text-xs text-muted-foreground">
                  {formatBstTimestamp(inc.created_at)}
                </span>
              </CardHeader>
              <CardContent className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div>
                  <p className="font-medium text-foreground">{inc.summary}</p>
                  <p className="text-muted-foreground">
                    Service: <span className="font-mono text-foreground">{inc.service}</span> ·{" "}
                    {inc.severity_reason}
                  </p>
                </div>
                <div className="font-mono text-muted-foreground">
                  Budget consumed: {inc.error_budget_consumed} · remaining:{" "}
                  {inc.error_budget_remaining}
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      </StateBoundary>
    </div>
  );
}

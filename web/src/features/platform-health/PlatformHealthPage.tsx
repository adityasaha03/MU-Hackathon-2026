import { useQuery } from "@tanstack/react-query";
import { Activity } from "lucide-react";
import { StateBoundary } from "@/components/StateViews";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient } from "@/lib/api-client";
import { formatBstTimestamp } from "@/lib/time";

export function PlatformHealthPage() {
  const alertsQuery = useQuery({
    queryKey: ["alerts"],
    queryFn: () => apiClient.getAlerts(),
  });

  const data = alertsQuery.data;

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-foreground">Platform Health (R13)</h2>
          <p className="text-xs text-muted-foreground">
            Self-observability SLO, worker dead-man&apos;s switch, 3 mandatory alerts, and degraded
            mode flags.
          </p>
        </div>
        {data ? (
          <div className="flex gap-2">
            <Badge variant={data.platform_slo_healthy ? "default" : "destructive"}>
              Platform SLO: {data.platform_slo_healthy ? "HEALTHY" : "DEGRADED"}
            </Badge>
            <Badge variant={data.dead_mans_switch_ok ? "secondary" : "destructive"}>
              Dead-Man&apos;s Switch: {data.dead_mans_switch_ok ? "OK" : "EXPIRED"}
            </Badge>
          </div>
        ) : null}
      </div>

      <StateBoundary
        loading={alertsQuery.isLoading}
        empty={!alertsQuery.isLoading && !alertsQuery.isError && !data}
        error={
          alertsQuery.isError
            ? {
                message: "Failed to load platform health alerts",
                detail: alertsQuery.error instanceof Error ? alertsQuery.error.message : undefined,
              }
            : null
        }
        degradedReason={
          data && data.degraded_flags.length > 0
            ? `Degraded flags: ${data.degraded_flags.join(", ")}`
            : null
        }
      >
        {data ? (
          <div className="grid gap-3">
            {data.alerts.map((alert) => (
              <Card key={alert.id} data-testid={`self-alert-${alert.alert_name}`}>
                <CardHeader className="flex flex-row items-center justify-between pb-2">
                  <CardTitle className="flex items-center gap-2 text-sm">
                    <Activity className="h-4 w-4 text-primary" />
                    <span className="font-mono">{alert.alert_name}</span>
                  </CardTitle>
                  <Badge variant={alert.state === "FIRING" ? "destructive" : "secondary"}>
                    {alert.state}
                  </Badge>
                </CardHeader>
                <CardContent className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="text-foreground">{alert.condition_detail}</span>
                  <div className="font-mono text-muted-foreground">
                    Fired: {formatBstTimestamp(alert.fired_at)}
                    {alert.cleared_at ? ` · Cleared: ${formatBstTimestamp(alert.cleared_at)}` : ""}
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>
        ) : null}
      </StateBoundary>
    </div>
  );
}

import { useQuery } from "@tanstack/react-query";
import { Shield } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";

const EXTENSION_PANELS = [
  { id: "E01", name: "Digital Twin (SimPy)", path: "/incidents/INC-001/twin-runs" },
  { id: "E02", name: "Checkpoints & Progressive Remediation", path: "/actions/ACT-001/checkpoints" },
  { id: "E03", name: "Tabular Q-Learning RL", path: "/learning/rl" },
  { id: "E04", name: "Federated Learning (Flower)", path: "/learning/federation" },
  { id: "E05", name: "Besu QBFT AuditAnchor", path: "/audit/anchors/BATCH-001" },
] as const;

export function ExtensionsPage() {
  const { role } = useAuth();
  const isSecurityReviewer = role === "security_reviewer";

  const securityQuery = useQuery({
    queryKey: ["security-events", role],
    queryFn: () => apiClient.getSecurityEvents(),
    enabled: isSecurityReviewer,
  });

  const panelQueries = EXTENSION_PANELS.map((panel) => ({
    ...panel,
    // eslint-disable-next-line react-hooks/rules-of-hooks
    query: useQuery({
      queryKey: ["ext-panel", panel.id],
      queryFn: async () => {
        try {
          return { enabled: true, data: await apiClient.getExtensionPanel(panel.path) };
        } catch (err) {
          if (err instanceof ApiError && (err.status === 404 || err.status === 501)) {
            return { enabled: false, data: null };
          }
          return { enabled: false, data: null };
        }
      },
    }),
  }));

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-foreground">P1 Extensions (E01–E05)</h2>
          <p className="text-xs text-muted-foreground">
            Read-only extension status & verification panels (disabled by default in P0 mode).
          </p>
        </div>
        <Badge variant="outline">P1 Extension Flags</Badge>
      </div>

      <div className="grid gap-3 md:grid-cols-2">
        {panelQueries.map(({ id, name, query }) => (
          <Card key={id} data-testid={`ext-panel-${id}`}>
            <CardHeader className="flex flex-row items-center justify-between pb-2">
              <CardTitle className="text-sm">
                {id}: {name}
              </CardTitle>
              <Badge variant={query.data?.enabled ? "default" : "secondary"}>
                {query.data?.enabled ? "ENABLED" : "Extension disabled / pending"}
              </Badge>
            </CardHeader>
            <CardContent className="text-xs text-muted-foreground">
              {query.data?.enabled
                ? JSON.stringify(query.data.data)
                : "Extension disabled / pending in P0 mode."}
            </CardContent>
          </Card>
        ))}
      </div>

      <Card data-testid="security-events-panel">
        <CardHeader className="flex flex-row items-center justify-between pb-2">
          <CardTitle className="flex items-center gap-2 text-sm">
            <Shield className="h-4 w-4 text-primary" />
            E05-A/B Security & DLP Events
          </CardTitle>
          <Badge variant={isSecurityReviewer ? "default" : "secondary"}>
            {isSecurityReviewer ? "security_reviewer" : `Restricted (${role})`}
          </Badge>
        </CardHeader>
        <CardContent className="text-xs">
          {!isSecurityReviewer ? (
            <p className="text-muted-foreground">
              Access restricted: switch to <span className="font-mono">security_reviewer</span> to
              inspect DLP allow/deny & encryption audit events.
            </p>
          ) : securityQuery.isLoading ? (
            <p className="text-muted-foreground">Loading security events...</p>
          ) : (
            <pre className="max-h-48 overflow-auto rounded border border-border bg-muted/40 p-2 font-mono text-[11px]">
              {JSON.stringify(securityQuery.data ?? [], null, 2)}
            </pre>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

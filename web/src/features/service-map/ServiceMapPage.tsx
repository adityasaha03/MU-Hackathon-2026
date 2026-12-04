import { useQuery } from "@tanstack/react-query";
import { ArrowRight, ShieldAlert } from "lucide-react";
import { StateBoundary } from "@/components/StateViews";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient } from "@/lib/api-client";

export function ServiceMapPage() {
  const servicesQuery = useQuery({
    queryKey: ["services"],
    queryFn: () => apiClient.getServices(),
  });
  const incidentsQuery = useQuery({
    queryKey: ["incidents"],
    queryFn: () => apiClient.getIncidents(),
  });

  const services = servicesQuery.data ?? [];
  const incidents = incidentsQuery.data ?? [];

  const impactedServices = new Set<string>();
  for (const inc of incidents) {
    if (inc.status !== "RESOLVED" && inc.blast_radius) {
      for (const svc of inc.blast_radius.affected_services) {
        impactedServices.add(svc);
      }
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-foreground">Service Dependency Map</h2>
          <p className="text-xs text-muted-foreground">
            Kolapata Pay directed topology, edge-path vs off-path classification, control-plane
            objects, and active blast-radius / retry-amplification overlays.
          </p>
        </div>
        <Badge variant="outline">{services.length} Services</Badge>
      </div>

      <StateBoundary
        loading={servicesQuery.isLoading || incidentsQuery.isLoading}
        empty={!servicesQuery.isLoading && !servicesQuery.isError && services.length === 0}
        error={
          servicesQuery.isError
            ? {
                message: "Failed to load service topology",
                detail:
                  servicesQuery.error instanceof Error ? servicesQuery.error.message : undefined,
              }
            : null
        }
      >
        {incidents.some((i) => i.status !== "RESOLVED" && i.blast_radius) ? (
          <Card className="border-destructive/40">
            <CardHeader className="pb-2">
              <CardTitle className="flex items-center gap-2 text-sm text-destructive">
                <ShieldAlert className="h-4 w-4" />
                Active Blast Radius & Retry Amplification Overlays
              </CardTitle>
            </CardHeader>
            <CardContent className="grid gap-2 sm:grid-cols-2">
              {incidents
                .filter((i) => i.status !== "RESOLVED" && i.blast_radius)
                .map((inc) => (
                  <div
                    key={inc.id}
                    className="rounded border border-border bg-muted/40 p-2.5 text-xs"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-foreground">{inc.id}</span>
                      <Badge variant="destructive">{inc.severity}</Badge>
                    </div>
                    <p className="mt-1 text-muted-foreground">{inc.summary}</p>
                    {inc.blast_radius ? (
                      <div className="mt-1.5 flex flex-wrap gap-2 font-mono text-foreground">
                        <span>
                          attempts/fail: {inc.blast_radius.attempts_per_failed_request}
                        </span>
                        <span>amplification: {inc.blast_radius.load_amplification}x</span>
                        <span>user errors: {inc.blast_radius.user_visible_errors}</span>
                      </div>
                    ) : null}
                  </div>
                ))}
            </CardContent>
          </Card>
        ) : null}

        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
          {services.map((svc) => {
            const impacted = impactedServices.has(svc.id);
            return (
              <Card
                key={svc.id}
                data-testid={`service-node-${svc.id}`}
                className={impacted ? "border-destructive/60" : undefined}
              >
                <CardHeader className="pb-2">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <CardTitle className="text-sm">{svc.name}</CardTitle>
                      <p className="font-mono text-xs text-muted-foreground">{svc.id}</p>
                    </div>
                    <div className="flex flex-col items-end gap-1">
                      <Badge variant={svc.on_edge_path ? "default" : "secondary"}>
                        {svc.on_edge_path ? "edge-path" : "off-path"}
                      </Badge>
                      {impacted ? <Badge variant="destructive">IMPACTED</Badge> : null}
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="flex flex-col gap-2 text-xs">
                  <div className="text-muted-foreground">
                    Owner: <span className="font-medium text-foreground">{svc.owning_team}</span>
                  </div>

                  <div>
                    <p className="mb-1 text-muted-foreground">Directed Dependencies:</p>
                    {svc.dependencies.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {svc.dependencies.map((dep) => (
                          <Badge key={dep} variant="outline" className="font-mono">
                            <ArrowRight className="mr-1 h-3 w-3" />
                            {dep}
                          </Badge>
                        ))}
                      </div>
                    ) : (
                      <span className="text-muted-foreground">Leaf service (no downstream)</span>
                    )}
                  </div>

                  <div>
                    <p className="mb-1 text-muted-foreground">Control-Plane Objects:</p>
                    <div className="flex flex-wrap gap-1">
                      {svc.control_plane_objects.map((obj) => (
                        <Badge key={obj} variant="secondary" className="font-mono text-[11px]">
                          {obj}
                        </Badge>
                      ))}
                    </div>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      </StateBoundary>
    </div>
  );
}

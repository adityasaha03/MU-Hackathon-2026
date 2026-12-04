import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { SlidersHorizontal } from "lucide-react";
import { StateBoundary } from "@/components/StateViews";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { SloEditorDialog } from "@/features/overview/SloEditorDialog";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import type { SloDto, TierEvaluationDto } from "@/lib/contracts";

const DEFAULT_FOUR_TIERS: TierEvaluationDto[] = [
  { tier: 1, name: "1h+5m (page)", long_burn_rate: "0.0", short_burn_rate: "0.0", threshold: "14.4", firing: false },
  { tier: 2, name: "6h+30m (page)", long_burn_rate: "0.0", short_burn_rate: "0.0", threshold: "6.0", firing: false },
  { tier: 3, name: "24h+2h (ticket)", long_burn_rate: "0.0", short_burn_rate: "0.0", threshold: "3.0", firing: false },
  { tier: 4, name: "72h+6h (budget)", long_burn_rate: "0.0", short_burn_rate: "0.0", threshold: "1.0", firing: false },
];

function mergeFourTiers(tiers: TierEvaluationDto[]): TierEvaluationDto[] {
  const byTier = new Map(tiers.map((t) => [t.tier, t]));
  return DEFAULT_FOUR_TIERS.map((def) => byTier.get(def.tier) ?? def);
}

export function OverviewPage() {
  const { role } = useAuth();
  const [editingSlo, setEditingSlo] = useState<SloDto | null>(null);

  const slosQuery = useQuery({
    queryKey: ["slos"],
    queryFn: () => apiClient.getSlo(),
  });

  const slos = slosQuery.data ?? [];
  const canEditSlo = role === "platform_engineer";

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-foreground">Operations Overview</h2>
          <p className="text-xs text-muted-foreground">
            Honest edge SLI (success / eligible), exclusion counterfactuals, 30d error budget, and
            4 paired burn-rate tiers.
          </p>
        </div>
        <Badge variant="outline">
          {canEditSlo ? "SLO Edit: Enabled (platform_engineer)" : `SLO Edit: Read-only (${role})`}
        </Badge>
      </div>

      {editingSlo ? (
        <SloEditorDialog slo={editingSlo} onClose={() => setEditingSlo(null)} />
      ) : null}

      <StateBoundary
        loading={slosQuery.isLoading}
        empty={!slosQuery.isLoading && !slosQuery.isError && slos.length === 0}
        error={
          slosQuery.isError
            ? {
                message: "Failed to load SLO evaluations",
                detail: slosQuery.error instanceof Error ? slosQuery.error.message : undefined,
              }
            : null
        }
      >
        <div className="grid gap-4">
          {slos.map((slo) => {
            const evalData = slo.current_evaluation;
            return (
              <Card key={slo.id} data-testid={`slo-card-${slo.service}`}>
                <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-2 pb-3">
                  <div>
                    <CardTitle className="flex items-center gap-2 text-base">
                      <span>{slo.service}</span>
                      <Badge variant="secondary">Objective {(Number(slo.objective) * 100).toFixed(2)}%</Badge>
                      <Badge variant="outline">{slo.strategy}</Badge>
                    </CardTitle>
                    <p className="text-xs text-muted-foreground">
                      {slo.window_days}d rolling window · Latency target {slo.latency_target_ms}ms ·
                      Low-traffic guard {slo.low_traffic_min_requests} reqs
                    </p>
                  </div>
                  <Button
                    type="button"
                    size="sm"
                    variant={canEditSlo ? "default" : "outline"}
                    disabled={!canEditSlo}
                    onClick={() => setEditingSlo(slo)}
                    data-testid={`edit-slo-${slo.service}`}
                  >
                    <SlidersHorizontal className="mr-1.5 h-3.5 w-3.5" />
                    Edit SLO
                  </Button>
                </CardHeader>

                <CardContent className="grid gap-4">
                  {evalData ? (
                    <>
                      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                        <div className="rounded border border-border bg-muted/40 p-3">
                          <p className="text-xs text-muted-foreground">Honest Edge SLI</p>
                          <p className="text-lg font-semibold text-foreground">
                            {(Number(evalData.sli_value) * 100).toFixed(2)}%
                          </p>
                          <p className="text-xs text-muted-foreground">
                            {evalData.numerator_success.toLocaleString()} /{" "}
                            {evalData.denominator_eligible.toLocaleString()} eligible (raw{" "}
                            {evalData.raw_total.toLocaleString()})
                          </p>
                        </div>

                        <div className="rounded border border-border bg-muted/40 p-3">
                          <p className="text-xs text-muted-foreground">30d Error Budget</p>
                          <p className="text-lg font-semibold text-foreground">
                            {(Number(evalData.error_budget_remaining) * 100).toFixed(1)}% left
                          </p>
                          <p className="text-xs text-muted-foreground">
                            Consumed: {(Number(evalData.error_budget_consumed) * 100).toFixed(2)}%
                          </p>
                        </div>

                        <div className="rounded border border-border bg-muted/40 p-3">
                          <p className="text-xs text-muted-foreground">Exclusions Removed</p>
                          <div className="mt-1 flex flex-wrap gap-1.5">
                            {Object.entries(evalData.excluded_counts).map(([rule, count]) => (
                              <Badge key={rule} variant="secondary">
                                {rule}: {count.toLocaleString()}
                              </Badge>
                            ))}
                          </div>
                        </div>

                        <div className="rounded border border-border bg-muted/40 p-3">
                          <p className="text-xs text-muted-foreground">Counterfactual SLI</p>
                          <div className="mt-1 flex flex-col gap-0.5 text-xs text-foreground">
                            {Object.entries(evalData.counterfactual_sli).map(([key, val]) => (
                              <div key={key} className="flex justify-between">
                                <span className="text-muted-foreground">{key}</span>
                                <span className="font-mono">
                                  {(Number(val) * 100).toFixed(2)}%
                                </span>
                              </div>
                            ))}
                          </div>
                        </div>
                      </div>

                      <div>
                        <p className="mb-2 text-xs font-medium text-muted-foreground">
                          4 Paired Multi-Window Burn-Rate Tiers
                        </p>
                        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                          {mergeFourTiers(evalData.tier_evaluations).map((tier) => (
                            <div
                              key={tier.tier}
                              data-testid={`burn-tier-${slo.service}-${tier.tier}`}
                              className="flex flex-col gap-1 rounded border border-border bg-card p-2.5 text-xs"
                            >
                              <div className="flex items-center justify-between">
                                <span className="font-semibold text-foreground">
                                  Tier {tier.tier}: {tier.name}
                                </span>
                                <Badge variant={tier.firing ? "destructive" : "secondary"}>
                                  {tier.firing ? "FIRING" : "OK"}
                                </Badge>
                              </div>
                              <div className="flex justify-between text-muted-foreground">
                                <span>Long / Short</span>
                                <span className="font-mono text-foreground">
                                  {tier.long_burn_rate}x / {tier.short_burn_rate}x
                                </span>
                              </div>
                              <div className="flex justify-between text-muted-foreground">
                                <span>Threshold</span>
                                <span className="font-mono">{tier.threshold}x</span>
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    </>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      No current evaluation available for this service.
                    </p>
                  )}
                </CardContent>
              </Card>
            );
          })}
        </div>
      </StateBoundary>
    </div>
  );
}

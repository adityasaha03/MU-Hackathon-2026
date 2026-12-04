import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { OctagonAlert, Play, UserCheck } from "lucide-react";
import { StateBoundary } from "@/components/StateViews";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import type { AutonomyLevel } from "@/lib/contracts";

const AUTONOMY_LEVELS: AutonomyLevel[] = ["L0", "L1", "L2", "L3"];

export function AgentControlPage() {
  const { role, actorId } = useAuth();
  const [autonomy, setAutonomy] = useState<AutonomyLevel>("L1");
  const [killSwitchActive, setKillSwitchActive] = useState(false);
  const [rationale, setRationale] = useState("Operator autonomy policy update");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const detailQuery = useQuery({
    queryKey: ["incident", "INC-001"],
    queryFn: () => apiClient.getIncident("INC-001"),
  });

  const canControl = role === "sre" || role === "platform_engineer";

  const controlMutation = useMutation({
    mutationFn: (params: {
      command: "set_autonomy" | "kill_switch" | "take_over" | "resume";
      level?: AutonomyLevel;
    }) =>
      apiClient.agentControl({
        incident_id: "INC-001",
        command: params.command,
        autonomy_level: params.level,
        actor: actorId,
        rationale,
      }),
    onSuccess: (res) => {
      setAutonomy(res.autonomy_level);
      setKillSwitchActive(res.kill_switch_active);
      setStatusMsg(
        `Command ${res.command} applied: autonomy=${res.autonomy_level} (${res.event_id})`,
      );
    },
  });

  const trajectory = detailQuery.data?.trajectory ?? [];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-foreground">Agent Control & Trajectory Replay</h2>
          <p className="text-xs text-muted-foreground">
            L0–L3 autonomy controls, global L0 kill switch (within 1 step), takeover, and
            step-by-step trajectory inspector.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant={autonomy === "L0" ? "destructive" : "default"} data-testid="autonomy-badge">
            Autonomy: {autonomy}
          </Badge>
          {killSwitchActive ? <Badge variant="destructive">KILL SWITCH ACTIVE</Badge> : null}
        </div>
      </div>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">Autonomy & Kill-Switch Controls</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3 text-xs">
          <input
            aria-label="Control Rationale"
            value={rationale}
            onChange={(e) => setRationale(e.target.value)}
            className="rounded border border-input bg-background px-2.5 py-1.5 text-foreground"
          />

          <div className="flex flex-wrap items-center gap-2">
            {AUTONOMY_LEVELS.map((lvl) => (
              <Button
                key={lvl}
                type="button"
                size="sm"
                variant={autonomy === lvl ? "default" : "outline"}
                disabled={!canControl || controlMutation.isPending}
                onClick={() => controlMutation.mutate({ command: "set_autonomy", level: lvl })}
              >
                Set {lvl}
              </Button>
            ))}

            <Button
              type="button"
              size="sm"
              variant="destructive"
              disabled={!canControl || controlMutation.isPending}
              onClick={() => controlMutation.mutate({ command: "kill_switch" })}
              data-testid="kill-switch-btn"
            >
              <OctagonAlert className="mr-1.5 h-3.5 w-3.5" />
              Kill Switch (Drop to L0)
            </Button>

            <Button
              type="button"
              size="sm"
              variant="secondary"
              disabled={!canControl || controlMutation.isPending}
              onClick={() => controlMutation.mutate({ command: "take_over" })}
            >
              <UserCheck className="mr-1.5 h-3.5 w-3.5" />
              Take Over
            </Button>

            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={!canControl || controlMutation.isPending}
              onClick={() => controlMutation.mutate({ command: "resume" })}
            >
              <Play className="mr-1.5 h-3.5 w-3.5" />
              Resume
            </Button>
          </div>

          {statusMsg ? (
            <p className="font-mono text-foreground" data-testid="control-status-msg">
              {statusMsg}
            </p>
          ) : null}
        </CardContent>
      </Card>

      <StateBoundary
        loading={detailQuery.isLoading}
        empty={false}
        error={
          detailQuery.isError
            ? {
                message: "Failed to load trajectory",
                detail: detailQuery.error instanceof Error ? detailQuery.error.message : undefined,
              }
            : null
        }
      >
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Recorded Trajectory Steps ({trajectory.length})</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-2 text-xs">
            {trajectory.length === 0 ? (
              <p className="text-muted-foreground">
                No agent trajectory steps recorded for INC-001 yet.
              </p>
            ) : (
              trajectory.map((step, idx) => (
                <pre
                  key={idx}
                  className="overflow-x-auto rounded border border-border bg-muted/40 p-2 font-mono text-[11px]"
                >
                  {JSON.stringify(step, null, 2)}
                </pre>
              ))
            )}
          </CardContent>
        </Card>
      </StateBoundary>
    </div>
  );
}

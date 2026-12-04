import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import type { ReplayResponseDto } from "@/lib/contracts";

const SCENARIOS = [
  "A", "B", "C", "D", "E", "F", "G", "H", "I",
  "J", "K", "L", "M", "N", "O", "P", "Q", "R",
] as const;

export function ScenarioLabPage() {
  const { role } = useAuth();
  const [scenarioId, setScenarioId] = useState<string>("A");
  const [mode, setMode] = useState<"fixture" | "otel_live">("fixture");
  const [reasoningAdapter, setReasoningAdapter] = useState<"rules" | "gemini" | "fault">("rules");
  const [runs, setRuns] = useState<ReplayResponseDto[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const canReplay = role === "sre" || role === "platform_engineer";

  const replayMutation = useMutation({
    mutationFn: () =>
      apiClient.replayScenario({
        scenario_id: scenarioId,
        mode,
        reasoning_adapter: reasoningAdapter,
      }),
    onSuccess: (res) => {
      setErrorMsg(null);
      setRuns((prev) => [res, ...prev]);
    },
    onError: (err: unknown) => {
      if (err instanceof ApiError) {
        setErrorMsg(`${err.body.error}: ${err.body.detail}`);
      } else {
        setErrorMsg("Replay failed.");
      }
    },
  });

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-foreground">Scenario Lab (A–R)</h2>
          <p className="text-xs text-muted-foreground">
            Replay synthetic/fixture scenarios via fixture or live OTel Collector pipeline without
            overwriting prior runs.
          </p>
        </div>
        <Badge variant="outline">Synthetic Fixture Replay</Badge>
      </div>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">Configure Replay Run</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 text-xs sm:grid-cols-4">
          <label className="flex flex-col gap-1">
            <span className="text-muted-foreground">Scenario (A–R)</span>
            <select
              aria-label="Scenario Selector"
              value={scenarioId}
              onChange={(e) => setScenarioId(e.target.value)}
              className="rounded border border-input bg-background px-2 py-1.5 text-foreground"
            >
              {SCENARIOS.map((sc) => (
                <option key={sc} value={sc}>
                  Scenario {sc}
                </option>
              ))}
            </select>
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-muted-foreground">Telemetry Mode</span>
            <select
              aria-label="Telemetry Mode"
              value={mode}
              onChange={(e) => setMode(e.target.value as "fixture" | "otel_live")}
              className="rounded border border-input bg-background px-2 py-1.5 text-foreground"
            >
              <option value="fixture">fixture</option>
              <option value="otel_live">otel_live</option>
            </select>
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-muted-foreground">Reasoning Adapter</span>
            <select
              aria-label="Reasoning Adapter"
              value={reasoningAdapter}
              onChange={(e) =>
                setReasoningAdapter(e.target.value as "rules" | "gemini" | "fault")
              }
              className="rounded border border-input bg-background px-2 py-1.5 text-foreground"
            >
              <option value="rules">rules</option>
              <option value="gemini">gemini</option>
              <option value="fault">fault</option>
            </select>
          </label>

          <div className="flex items-end">
            <Button
              type="button"
              size="sm"
              disabled={!canReplay || replayMutation.isPending}
              onClick={() => replayMutation.mutate()}
              data-testid="run-replay-btn"
            >
              <Play className="mr-1.5 h-3.5 w-3.5" />
              {replayMutation.isPending ? "Replaying..." : "Run Replay"}
            </Button>
          </div>
          {errorMsg ? <p className="text-destructive sm:col-span-4">{errorMsg}</p> : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">Replay History ({runs.length})</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-2 text-xs">
          {runs.length === 0 ? (
            <p className="text-muted-foreground">No scenario replays triggered in this session.</p>
          ) : (
            runs.map((run) => (
              <div
                key={run.run_id}
                data-testid={`replay-run-${run.run_id}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-muted/40 p-2.5 font-mono"
              >
                <div className="flex items-center gap-2">
                  <Badge variant="default">Scenario {run.scenario_id}</Badge>
                  <span className="text-foreground">{run.run_id}</span>
                  <Badge variant="secondary">{run.incident_id}</Badge>
                </div>
                <span className="text-muted-foreground">
                  {run.mode} · {run.reasoning_adapter}
                </span>
              </div>
            ))
          )}
        </CardContent>
      </Card>
    </div>
  );
}

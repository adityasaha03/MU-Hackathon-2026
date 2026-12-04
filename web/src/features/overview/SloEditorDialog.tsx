import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import type { BudgetingStrategy, SloDto } from "@/lib/contracts";

interface SloEditorDialogProps {
  slo: SloDto;
  onClose: () => void;
}

export function SloEditorDialog({ slo, onClose }: SloEditorDialogProps) {
  const { role } = useAuth();
  const queryClient = useQueryClient();
  const canEdit = role === "platform_engineer";

  const [objective, setObjective] = useState(slo.objective);
  const [windowDays, setWindowDays] = useState(String(slo.window_days));
  const [latencyTargetMs, setLatencyTargetMs] = useState(String(slo.latency_target_ms));
  const [strategy, setStrategy] = useState<BudgetingStrategy>(slo.strategy);
  const [exclusions, setExclusions] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(slo.exclusions.map((ex) => [ex.id, ex.enabled])),
  );
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      apiClient.updateSlo(slo.service, {
        objective,
        window_days: Number(windowDays),
        latency_target_ms: Number(latencyTargetMs),
        strategy,
        exclusions: Object.entries(exclusions).map(([id, enabled]) => ({ id, enabled })),
      }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["slos"] });
      onClose();
    },
    onError: (err: unknown) => {
      if (err instanceof ApiError) {
        setErrorMsg(`${err.body.error}: ${err.body.detail}`);
      } else {
        setErrorMsg("Failed to update SLO configuration.");
      }
    },
  });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!canEdit) return;
    setErrorMsg(null);
    mutation.mutate();
  };

  return (
    <Card className="border-primary/40 bg-card" data-testid="slo-editor-dialog">
      <CardHeader className="flex flex-row items-center justify-between pb-3">
        <CardTitle className="text-base">Edit SLO — {slo.service}</CardTitle>
        <Button variant="ghost" size="sm" onClick={onClose} type="button">
          Close
        </Button>
      </CardHeader>
      <CardContent>
        {!canEdit ? (
          <p className="mb-3 rounded border border-border bg-muted px-3 py-2 text-xs text-muted-foreground">
            Read-only: only <span className="font-semibold text-foreground">platform_engineer</span>{" "}
            can submit live SLO updates (current role: {role}).
          </p>
        ) : null}

        <form onSubmit={handleSubmit} className="grid gap-3 md:grid-cols-2">
          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium text-muted-foreground">Objective (0–1)</span>
            <input
              aria-label="SLO Objective"
              type="text"
              value={objective}
              onChange={(e) => setObjective(e.target.value)}
              disabled={!canEdit || mutation.isPending}
              className="rounded border border-input bg-background px-2.5 py-1.5 text-sm text-foreground"
            />
          </label>

          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium text-muted-foreground">Window (days)</span>
            <input
              aria-label="Window Days"
              type="number"
              min={1}
              value={windowDays}
              onChange={(e) => setWindowDays(e.target.value)}
              disabled={!canEdit || mutation.isPending}
              className="rounded border border-input bg-background px-2.5 py-1.5 text-sm text-foreground"
            />
          </label>

          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium text-muted-foreground">Latency Target (ms)</span>
            <input
              aria-label="Latency Target ms"
              type="number"
              min={1}
              value={latencyTargetMs}
              onChange={(e) => setLatencyTargetMs(e.target.value)}
              disabled={!canEdit || mutation.isPending}
              className="rounded border border-input bg-background px-2.5 py-1.5 text-sm text-foreground"
            />
          </label>

          <label className="flex flex-col gap-1 text-xs">
            <span className="font-medium text-muted-foreground">Budgeting Strategy</span>
            <select
              aria-label="Budgeting Strategy"
              value={strategy}
              onChange={(e) => setStrategy(e.target.value as BudgetingStrategy)}
              disabled={!canEdit || mutation.isPending}
              className="rounded border border-input bg-background px-2.5 py-1.5 text-sm text-foreground"
            >
              <option value="occurrences">occurrences</option>
              <option value="timeslices">timeslices</option>
            </select>
          </label>

          <div className="md:col-span-2">
            <p className="mb-1.5 text-xs font-medium text-muted-foreground">Exclusions</p>
            <div className="flex flex-wrap gap-3">
              {slo.exclusions.map((ex) => (
                <label key={ex.id} className="flex items-center gap-1.5 text-xs text-foreground">
                  <input
                    type="checkbox"
                    checked={Boolean(exclusions[ex.id])}
                    disabled={!canEdit || mutation.isPending}
                    onChange={(e) =>
                      setExclusions((prev) => ({ ...prev, [ex.id]: e.target.checked }))
                    }
                  />
                  <span>{ex.description}</span>
                </label>
              ))}
            </div>
          </div>

          {errorMsg ? (
            <p className="md:col-span-2 text-xs text-destructive">{errorMsg}</p>
          ) : null}

          <div className="flex justify-end gap-2 md:col-span-2">
            <Button type="button" variant="outline" size="sm" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={!canEdit || mutation.isPending}>
              {mutation.isPending ? "Saving..." : "Save & Recompute"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

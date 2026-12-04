import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Download, FileText } from "lucide-react";
import { StateBoundary } from "@/components/StateViews";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { formatBstTimestamp } from "@/lib/time";

export function LearningAuditPage() {
  const { role } = useAuth();
  const [pirMarkdown, setPirMarkdown] = useState<string | null>(null);

  const calQuery = useQuery({
    queryKey: ["calibration"],
    queryFn: () => apiClient.getLearningCalibration(),
  });
  const historyQuery = useQuery({
    queryKey: ["history", "INC-001"],
    queryFn: () => apiClient.getHistory("INC-001"),
  });

  const canGeneratePir =
    role === "sre" || role === "engineering_manager" || role === "platform_engineer";

  const pirMutation = useMutation({
    mutationFn: () => apiClient.generatePostIncidentReview("INC-001"),
    onSuccess: (res) => setPirMarkdown(res.markdown),
  });

  const handleDownloadJsonl = () => {
    const events = historyQuery.data ?? [];
    const jsonl = events.map((e) => JSON.stringify(e)).join("\n");
    const blob = new Blob([jsonl], { type: "application/x-ndjson" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "cha-bagan-audit-history.jsonl";
    a.click();
    URL.revokeObjectURL(url);
  };

  const cal = calQuery.data;

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-foreground">Learning, Calibration & Audit</h2>
          <p className="text-xs text-muted-foreground">
            R14 calibration metrics with explicit denominators, stored operator corrections, PIR
            generator, and JSONL audit export.
          </p>
        </div>
        <div className="flex gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={!canGeneratePir || pirMutation.isPending}
            onClick={() => pirMutation.mutate()}
          >
            <FileText className="mr-1.5 h-3.5 w-3.5" />
            Generate PIR
          </Button>
          <Button type="button" size="sm" variant="secondary" onClick={handleDownloadJsonl}>
            <Download className="mr-1.5 h-3.5 w-3.5" />
            Export JSONL
          </Button>
        </div>
      </div>

      <StateBoundary
        loading={calQuery.isLoading}
        empty={!calQuery.isLoading && !calQuery.isError && !cal}
        error={
          calQuery.isError
            ? {
                message: "Failed to load calibration metrics",
                detail: calQuery.error instanceof Error ? calQuery.error.message : undefined,
              }
            : null
        }
      >
        {cal ? (
          <div className="grid gap-4">
            <div className="grid gap-3 sm:grid-cols-3">
              {cal.metrics.map((m) => (
                <Card key={m.name} data-testid={`calibration-card-${m.name}`}>
                  <CardHeader className="pb-1">
                    <CardTitle className="font-mono text-xs text-muted-foreground">
                      {m.name}
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-lg font-semibold text-foreground">
                      {(Number(m.value) * 100).toFixed(1)}%
                    </p>
                    <p className="font-mono text-xs text-muted-foreground">
                      {m.numerator} / {m.denominator}
                    </p>
                  </CardContent>
                </Card>
              ))}
            </div>

            {pirMarkdown ? (
              <Card data-testid="pir-preview">
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">Generated Post-Incident Review</CardTitle>
                </CardHeader>
                <CardContent>
                  <pre className="whitespace-pre-wrap rounded border border-border bg-muted/40 p-2.5 font-mono text-xs">
                    {pirMarkdown}
                  </pre>
                </CardContent>
              </Card>
            ) : null}

            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">
                  Stored Operator Corrections ({cal.corrections.length})
                </CardTitle>
              </CardHeader>
              <CardContent className="grid gap-2 text-xs">
                {cal.corrections.map((c) => (
                  <div
                    key={c.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-muted/40 p-2"
                  >
                    <div>
                      <Badge variant="outline" className="mr-2 font-mono">
                        {c.service_id}
                      </Badge>
                      <span className="font-mono text-foreground">{c.failure_mechanism}</span>
                      <p className="mt-1 text-muted-foreground">{c.rationale}</p>
                    </div>
                    <span className="font-mono text-muted-foreground">
                      {c.actor} · {formatBstTimestamp(c.created_at)}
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

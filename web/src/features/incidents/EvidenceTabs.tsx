import { useState } from "react";
import { ExternalLink } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { EvidenceGapDto, ObservationsDto, QueryRecordDto } from "@/lib/contracts";

interface EvidenceTabsProps {
  observations: ObservationsDto | undefined;
  queryRecords: QueryRecordDto[];
  gaps: EvidenceGapDto[];
  revisions: Array<Record<string, unknown>>;
  sourcesSearched: string[];
}

type TabKey = "metrics" | "logs" | "traces" | "queries" | "changes";

export function EvidenceTabs({
  observations,
  queryRecords,
  gaps,
  revisions,
  sourcesSearched,
}: EvidenceTabsProps) {
  const [tab, setTab] = useState<TabKey>("queries");
  const allQueries = queryRecords.length > 0 ? queryRecords : (observations?.query_records ?? []);
  const allGaps = gaps.length > 0 ? gaps : (observations?.gaps ?? []);

  return (
    <Card data-testid="evidence-tabs">
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 pb-3">
        <CardTitle className="text-base">Telemetry Evidence & 4 Change Sources</CardTitle>
        <div className="flex flex-wrap gap-1.5" data-testid="sources-searched">
          {sourcesSearched.map((src) => (
            <Badge key={src} variant="secondary">
              source: {src}
            </Badge>
          ))}
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-3 text-xs">
        {allGaps.length > 0 ? (
          <Alert variant="destructive" data-testid="evidence-gaps-banner">
            <AlertTitle>Telemetry Query Gaps Detected</AlertTitle>
            <AlertDescription>
              {allGaps.map((g, idx) => (
                <div key={`${g.backend}-${idx}`}>
                  [{g.backend}] {g.gap_type}: {g.description}
                </div>
              ))}
            </AlertDescription>
          </Alert>
        ) : null}

        <div className="flex flex-wrap gap-1.5 border-b border-border pb-2">
          {(
            [
              ["queries", `Queries (${allQueries.length})`],
              ["metrics", `Metrics (${observations?.metrics.length ?? 0})`],
              ["logs", `Logs (${observations?.logs.length ?? 0})`],
              ["traces", `Traces (${observations?.spans.length ?? 0})`],
              ["changes", `Changes (${revisions.length})`],
            ] as const
          ).map(([key, label]) => (
            <Button
              key={key}
              type="button"
              size="sm"
              variant={tab === key ? "default" : "outline"}
              onClick={() => setTab(key)}
            >
              {label}
            </Button>
          ))}
        </div>

        {tab === "queries" ? (
          <div className="grid gap-2">
            {allQueries.map((q, idx) => (
              <div
                key={`${q.backend}-${idx}`}
                className="rounded border border-border bg-muted/40 p-2.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Badge variant="outline">{q.backend}</Badge>
                  <span className="font-mono text-muted-foreground">{q.duration_ms}ms</span>
                </div>
                <pre className="mt-1.5 overflow-x-auto font-mono text-[11px] text-foreground">
                  {q.query_text}
                </pre>
                <div className="mt-1.5 flex items-center justify-between gap-2">
                  <span className="text-muted-foreground">
                    Results: {q.result_ids.join(", ") || "none"}
                  </span>
                  <a
                    href={q.clickable_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-primary hover:underline"
                  >
                    Open Query <ExternalLink className="h-3 w-3" />
                  </a>
                </div>
              </div>
            ))}
          </div>
        ) : null}

        {tab === "metrics" ? (
          <pre className="max-h-60 overflow-auto rounded border border-border bg-muted/40 p-2.5 font-mono text-[11px]">
            {JSON.stringify(observations?.metrics ?? [], null, 2)}
          </pre>
        ) : null}

        {tab === "logs" ? (
          <pre className="max-h-60 overflow-auto rounded border border-border bg-muted/40 p-2.5 font-mono text-[11px]">
            {JSON.stringify(observations?.logs ?? [], null, 2)}
          </pre>
        ) : null}

        {tab === "traces" ? (
          <pre className="max-h-60 overflow-auto rounded border border-border bg-muted/40 p-2.5 font-mono text-[11px]">
            {JSON.stringify(observations?.spans ?? [], null, 2)}
          </pre>
        ) : null}

        {tab === "changes" ? (
          <div className="grid gap-2">
            {revisions.length === 0 ? (
              <p className="text-muted-foreground">
                No change events matched in window (searched: {sourcesSearched.join(", ")}).
              </p>
            ) : (
              <pre className="max-h-60 overflow-auto rounded border border-border bg-muted/40 p-2.5 font-mono text-[11px]">
                {JSON.stringify(revisions, null, 2)}
              </pre>
            )}
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

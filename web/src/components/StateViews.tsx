import type { ReactNode } from "react";
import { AlertTriangle, Inbox, Loader2 } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Card, CardContent } from "@/components/ui/card";

export function DegradedBanner({ reason }: { reason: string }) {
  return (
    <Alert variant="destructive" data-testid="degraded-banner">
      <AlertTitle className="flex items-center gap-2">
        <AlertTriangle className="h-4 w-4" />
        Degraded Mode Active
      </AlertTitle>
      <AlertDescription>{reason}</AlertDescription>
    </Alert>
  );
}

export function LoadingView({ label = "Loading operational telemetry..." }: { label?: string }) {
  return (
    <Card>
      <CardContent className="flex items-center gap-2 p-6 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" />
        <span>{label}</span>
      </CardContent>
    </Card>
  );
}

export function EmptyView({ label = "No records found for the active filter." }: { label?: string }) {
  return (
    <Card>
      <CardContent className="flex items-center gap-2 p-6 text-sm text-muted-foreground">
        <Inbox className="h-4 w-4" />
        <span>{label}</span>
      </CardContent>
    </Card>
  );
}

export function ErrorView({ message, detail }: { message: string; detail?: string }) {
  return (
    <Alert variant="destructive">
      <AlertTitle>{message}</AlertTitle>
      {detail ? <AlertDescription>{detail}</AlertDescription> : null}
    </Alert>
  );
}

export interface StateBoundaryProps {
  loading: boolean;
  empty: boolean;
  error: { message: string; detail?: string } | null;
  degradedReason?: string | null;
  children: ReactNode;
}

export function StateBoundary({
  loading,
  empty,
  error,
  degradedReason,
  children,
}: StateBoundaryProps) {
  return (
    <div className="flex flex-col gap-3">
      {degradedReason ? <DegradedBanner reason={degradedReason} /> : null}
      {loading ? (
        <LoadingView />
      ) : error ? (
        <ErrorView message={error.message} detail={error.detail} />
      ) : empty ? (
        <EmptyView />
      ) : (
        children
      )}
    </div>
  );
}

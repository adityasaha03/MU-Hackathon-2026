import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Bell, Send } from "lucide-react";
import { StateBoundary } from "@/components/StateViews";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient, ApiError } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { formatBstTimestamp } from "@/lib/time";

export function NotificationsPage() {
  const { role } = useAuth();
  const [testResult, setTestResult] = useState<string | null>(null);

  const notificationsQuery = useQuery({
    queryKey: ["notifications"],
    queryFn: () => apiClient.getNotifications(),
  });

  const canTest = role === "security_reviewer" || role === "platform_engineer";

  const testMutation = useMutation({
    mutationFn: () => apiClient.sendTestNotification(),
    onSuccess: (res) => setTestResult(`${res.status}: ${res.detail}`),
    onError: (err: unknown) => {
      if (err instanceof ApiError) {
        setTestResult(`${err.body.error}: ${err.body.detail}`);
      } else {
        setTestResult("Notification test endpoint unavailable (P2 flag off).");
      }
    },
  });

  const notifications = notificationsQuery.data ?? [];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold text-foreground">Notifications Outbox</h2>
          <p className="text-xs text-muted-foreground">
            Transactional outbox notifications (P0 in-app) and optional P2 Telegram test trigger.
          </p>
        </div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={!canTest || testMutation.isPending}
          onClick={() => testMutation.mutate()}
        >
          <Send className="mr-1.5 h-3.5 w-3.5" />
          Send Test Notification
        </Button>
      </div>

      {testResult ? (
        <p className="rounded border border-border bg-muted/40 p-2 font-mono text-xs text-foreground">
          {testResult}
        </p>
      ) : null}

      <StateBoundary
        loading={notificationsQuery.isLoading}
        empty={!notificationsQuery.isLoading && !notificationsQuery.isError && notifications.length === 0}
        error={
          notificationsQuery.isError
            ? {
                message: "Notifications outbox unavailable",
                detail:
                  notificationsQuery.error instanceof Error
                    ? notificationsQuery.error.message
                    : undefined,
              }
            : null
        }
      >
        <div className="grid gap-2">
          {notifications.map((n) => (
            <Card key={n.notification_id}>
              <CardHeader className="flex flex-row items-center justify-between pb-2">
                <CardTitle className="flex items-center gap-2 text-sm">
                  <Bell className="h-4 w-4 text-primary" />
                  <span className="font-mono">{n.kind}</span>
                </CardTitle>
                <Badge variant={n.state === "SENT" ? "default" : "secondary"}>{n.state}</Badge>
              </CardHeader>
              <CardContent className="flex flex-wrap justify-between gap-2 text-xs text-muted-foreground">
                <span>
                  {n.channel} -&gt; {n.recipient} (event {n.event_id})
                </span>
                <span className="font-mono">{formatBstTimestamp(n.created_at)}</span>
              </CardContent>
            </Card>
          ))}
        </div>
      </StateBoundary>
    </div>
  );
}

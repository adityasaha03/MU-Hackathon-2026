import type { ReactNode } from "react";
import { NavLink } from "react-router-dom";
import {
  Activity,
  Bell,
  Bot,
  Boxes,
  CheckCircle2,
  ClipboardCheck,
  FileSearch,
  FlaskConical,
  HeartPulse,
  Network,
  ShieldAlert,
} from "lucide-react";
import type { AutonomyLevel, Role } from "@/lib/contracts";
import { useAuth } from "@/lib/auth-context";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Select, Separator } from "@/components/ui/primitives";
import { DegradedBanner } from "@/components/StateViews";

export interface NavItem {
  to: string;
  label: string;
  icon: typeof Activity;
}

export const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "Overview", icon: Activity },
  { to: "/topology", label: "Service Map", icon: Network },
  { to: "/incidents", label: "Incidents", icon: ShieldAlert },
  { to: "/plans", label: "Plans & Approvals", icon: ClipboardCheck },
  { to: "/agent", label: "Agent Control", icon: Bot },
  { to: "/verification", label: "Verification", icon: CheckCircle2 },
  { to: "/scenario-lab", label: "Scenario Lab", icon: FlaskConical },
  { to: "/health", label: "Platform Health", icon: HeartPulse },
  { to: "/learning-audit", label: "Learning & Audit", icon: FileSearch },
  { to: "/notifications", label: "Notifications", icon: Bell },
  { to: "/extensions", label: "Extensions", icon: Boxes },
];

const ROLES: Role[] = [
  "sre",
  "platform_engineer",
  "service_owner",
  "engineering_manager",
  "viewer",
  "security_reviewer",
];

export interface AppShellProps {
  children: ReactNode;
  autonomyLevel?: AutonomyLevel;
  killSwitchActive?: boolean;
  degradedReason?: string | null;
}

export function AppShell({
  children,
  autonomyLevel = "L1",
  killSwitchActive = false,
  degradedReason = null,
}: AppShellProps) {
  const { role, actorId, switching, switchRole } = useAuth();

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      <aside className="flex w-64 shrink-0 flex-col border-r border-border bg-card p-4">
        <div className="mb-4">
          <div className="text-sm font-bold tracking-tight">CHA-BAGAN OPS AI</div>
          <div className="text-xs text-muted-foreground">Kolapata Pay SRE Command</div>
        </div>
        <Separator className="mb-3" />
        <nav className="flex flex-1 flex-col gap-1" aria-label="Primary navigation">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-2 rounded-md px-3 py-2 text-sm transition-colors",
                    isActive
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:bg-accent hover:text-accent-foreground",
                  )
                }
              >
                <Icon className="h-4 w-4" />
                <span>{item.label}</span>
              </NavLink>
            );
          })}
        </nav>
      </aside>

      <div className="flex flex-1 flex-col">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-card px-6 py-3">
          <div className="flex items-center gap-2">
            <Badge variant="outline" data-testid="autonomy-badge">
              Autonomy: {autonomyLevel}
            </Badge>
            <Badge variant={killSwitchActive ? "destructive" : "secondary"}>
              {killSwitchActive ? "KILL SWITCH ACTIVE (L0)" : "Kill Switch: Ready"}
            </Badge>
          </div>

          <div className="flex items-center gap-3">
            <Badge variant="secondary" data-testid="active-role-badge">
              {actorId} ({role})
            </Badge>
            <Select
              aria-label="Switch demo role"
              value={role}
              disabled={switching}
              onChange={(e) => {
                void switchRole(e.target.value as Role);
              }}
            >
              {ROLES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </Select>
          </div>
        </header>

        <main className="flex-1 space-y-4 p-6">
          {degradedReason ? <DegradedBanner reason={degradedReason} /> : null}
          {children}
        </main>
      </div>
    </div>
  );
}

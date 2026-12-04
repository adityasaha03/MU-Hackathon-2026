import { Route, Routes } from "react-router-dom";
import { AppShell } from "./AppShell";
import { AgentControlPage } from "@/features/agent-control/AgentControlPage";
import { IncidentDetailPage } from "@/features/incidents/IncidentDetailPage";
import { IncidentsListPage } from "@/features/incidents/IncidentsListPage";
import { LearningAuditPage } from "@/features/learning-audit/LearningAuditPage";
import { OverviewPage } from "@/features/overview/OverviewPage";
import { PlaceholderPage } from "@/features/overview/PlaceholderPage";
import { PlansApprovalsPage } from "@/features/plans/PlansApprovalsPage";
import { PlatformHealthPage } from "@/features/platform-health/PlatformHealthPage";
import { ServiceMapPage } from "@/features/service-map/ServiceMapPage";
import { VerificationPage } from "@/features/verification/VerificationPage";

export function App() {
  return (
    <AppShell>
      <Routes>
        <Route path="/" element={<OverviewPage />} />
        <Route path="/overview" element={<OverviewPage />} />
        <Route path="/topology" element={<ServiceMapPage />} />
        <Route path="/service-map" element={<ServiceMapPage />} />
        <Route path="/incidents" element={<IncidentsListPage />} />
        <Route path="/incidents/:id" element={<IncidentDetailPage />} />
        <Route path="/plans" element={<PlansApprovalsPage />} />
        <Route path="/agent" element={<AgentControlPage />} />
        <Route path="/agent-control" element={<AgentControlPage />} />
        <Route path="/verification" element={<VerificationPage />} />
        <Route
          path="/scenario-lab"
          element={
            <PlaceholderPage
              title="Scenario Lab"
              description="Replay Scenarios A-R and advanced variants."
            />
          }
        />
        <Route path="/health" element={<PlatformHealthPage />} />
        <Route path="/platform-health" element={<PlatformHealthPage />} />
        <Route path="/learning-audit" element={<LearningAuditPage />} />
        <Route
          path="/notifications"
          element={
            <PlaceholderPage
              title="Notifications"
              description="In-app transactional outbox notifications and P2 Telegram test trigger."
            />
          }
        />
        <Route
          path="/extensions"
          element={
            <PlaceholderPage
              title="Extensions (E01-E05)"
              description="Digital Twin, Checkpoints, RL, Federated Learning, and Besu QBFT."
            />
          }
        />
      </Routes>
    </AppShell>
  );
}

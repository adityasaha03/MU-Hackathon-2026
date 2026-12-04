import { Route, Routes } from "react-router-dom";
import { AppShell } from "./AppShell";
import { IncidentDetailPage } from "@/features/incidents/IncidentDetailPage";
import { IncidentsListPage } from "@/features/incidents/IncidentsListPage";
import { OverviewPage } from "@/features/overview/OverviewPage";
import { PlaceholderPage } from "@/features/overview/PlaceholderPage";
import { PlansApprovalsPage } from "@/features/plans/PlansApprovalsPage";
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
        <Route
          path="/agent"
          element={
            <PlaceholderPage
              title="Agent Control"
              description="L0-L3 autonomy controls, kill switch, and step-by-step trajectory replay."
            />
          }
        />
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
        <Route
          path="/health"
          element={
            <PlaceholderPage
              title="Platform Health"
              description="Self-observability SLO, dead-man's switch, and 3 mandatory alerts."
            />
          }
        />
        <Route
          path="/learning-audit"
          element={
            <PlaceholderPage
              title="Learning & Audit"
              description="Calibration metrics, operator corrections, PIR, and JSONL audit export."
            />
          }
        />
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

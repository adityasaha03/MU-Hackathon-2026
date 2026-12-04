import { Route, Routes } from "react-router-dom";
import { AppShell } from "./AppShell";
import { PlaceholderPage } from "@/features/overview/PlaceholderPage";

export function App() {
  return (
    <AppShell>
      <Routes>
        <Route
          path="/"
          element={
            <PlaceholderPage
              title="Operations Overview"
              description="SLI/SLO, counterfactuals, 4 paired burn tiers, and live SLO configuration."
            />
          }
        />
        <Route
          path="/topology"
          element={
            <PlaceholderPage
              title="Service Dependency Map"
              description="Kolapata Pay directed topology and blast-radius explorer."
            />
          }
        />
        <Route
          path="/incidents"
          element={
            <PlaceholderPage
              title="Incidents"
              description="Incident list, attribution diff, and PromQL/LogQL/TraceQL evidence."
            />
          }
        />
        <Route
          path="/plans"
          element={
            <PlaceholderPage
              title="Plans & Approvals"
              description="Ordered recovery ladder, safety gates, Git Saga, and idempotent actions."
            />
          }
        />
        <Route
          path="/agent"
          element={
            <PlaceholderPage
              title="Agent Control"
              description="L0-L3 autonomy controls, kill switch, and step-by-step trajectory replay."
            />
          }
        />
        <Route
          path="/verification"
          element={
            <PlaceholderPage
              title="Verification & Closure"
              description="Independent cause_removed vs symptom_resolved verification and closure."
            />
          }
        />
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

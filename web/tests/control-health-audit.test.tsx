import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AppProviders } from "@/app/providers";
import { AgentControlPage } from "@/features/agent-control/AgentControlPage";
import { LearningAuditPage } from "@/features/learning-audit/LearningAuditPage";
import { PlatformHealthPage } from "@/features/platform-health/PlatformHealthPage";

describe("F05 Agent Control, Platform Health & Learning/Audit", () => {
  it("dispatches kill_switch and updates autonomy indicator to L0", async () => {
    render(
      <AppProviders>
        <AgentControlPage />
      </AppProviders>,
    );

    expect(screen.getByTestId("autonomy-badge").textContent).toContain("L1");
    fireEvent.click(screen.getByTestId("kill-switch-btn"));

    await waitFor(() => {
      expect(screen.getByTestId("autonomy-badge").textContent).toContain("L0");
    });
    expect(screen.getByTestId("control-status-msg").textContent).toContain("kill_switch");
  });

  it("renders all 3 mandatory R13 alerts on PlatformHealthPage", async () => {
    render(
      <AppProviders>
        <PlatformHealthPage />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("self-alert-burn_threshold")).toBeInTheDocument();
    });
    expect(screen.getByTestId("self-alert-worker_stall_queue_age")).toBeInTheDocument();
    expect(screen.getByTestId("self-alert-self_heal_conflict")).toBeInTheDocument();
  });

  it("displays calibration metrics with explicit numerator / denominator counts", async () => {
    render(
      <AppProviders>
        <LearningAuditPage />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("calibration-card-attribution_precision")).toBeInTheDocument();
    });
    expect(screen.getByText("8 / 9")).toBeInTheDocument();
    expect(screen.getByText("3 / 3")).toBeInTheDocument();
    expect(screen.getByText("12 / 12")).toBeInTheDocument();
  });
});

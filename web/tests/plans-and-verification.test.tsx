import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AppProviders } from "@/app/providers";
import { PlansApprovalsPage } from "@/features/plans/PlansApprovalsPage";
import { VerificationPage } from "@/features/verification/VerificationPage";
import { apiClient, ApiError } from "@/lib/api-client";

describe("F04 Plans, Approvals, Saga Execution & Verification", () => {
  it("renders 409 SELF_HEAL_CONFLICT refusal alert clearly without crashing", async () => {
    const spy = vi.spyOn(apiClient, "executeAction").mockRejectedValueOnce(
      new ApiError(409, {
        error: "SELF_HEAL_CONFLICT",
        message: "ArgoCD self-heal owns DestinationRule/ledger-service",
        detail: "Route remediation through Git PR Saga instead of direct cluster write.",
      }),
    );

    render(
      <AppProviders>
        <PlansApprovalsPage />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("plan-action-card")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Execute Action \(Idempotent\)/i }));

    await waitFor(() => {
      expect(screen.getByTestId("safety-refusal-alert")).toBeInTheDocument();
    });
    expect(screen.getByText(/Refused: SELF_HEAL_CONFLICT/i)).toBeInTheDocument();
    spy.mockRestore();
  });

  it("displays cause_removed=true and symptom_resolved=false separately and highlights Case M storm", () => {
    render(
      <AppProviders>
        <VerificationPage />
      </AppProviders>,
    );

    expect(screen.getByText(/cause_removed: true/i)).toBeInTheDocument();
    expect(screen.getByText(/symptom_resolved: false/i)).toBeInTheDocument();
    expect(screen.getByTestId("metastable-storm-alert")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Close Incident \(RESOLVED\)/i })).toBeDisabled();
  });
});

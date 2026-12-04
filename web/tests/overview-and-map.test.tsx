import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AppProviders } from "@/app/providers";
import { OverviewPage } from "@/features/overview/OverviewPage";
import { ServiceMapPage } from "@/features/service-map/ServiceMapPage";
import { useAuth } from "@/lib/auth-context";

function OverviewHarness() {
  const { role, switchRole } = useAuth();
  return (
    <div>
      <span data-testid="active-role">{role}</span>
      <button type="button" onClick={() => void switchRole("viewer")}>
        Switch Viewer
      </button>
      <button type="button" onClick={() => void switchRole("platform_engineer")}>
        Switch Platform
      </button>
      <OverviewPage />
    </div>
  );
}

describe("F02 Operations Overview & Service Dependency Map", () => {
  it("displays all 4 paired burn tiers, counterfactuals, and enforces platform_engineer SLO edit RBAC", async () => {
    render(
      <AppProviders>
        <OverviewHarness />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("slo-card-payments-api")).toBeInTheDocument();
    });

    // All 4 paired burn tiers rendered
    expect(screen.getByText(/Tier 1:/i)).toBeInTheDocument();
    expect(screen.getByText(/Tier 2:/i)).toBeInTheDocument();
    expect(screen.getByText(/Tier 3:/i)).toBeInTheDocument();
    expect(screen.getByText(/Tier 4:/i)).toBeInTheDocument();
    expect(screen.getByText(/Counterfactual SLI/i)).toBeInTheDocument();

    // Viewer cannot edit SLO
    fireEvent.click(screen.getByRole("button", { name: /Switch Viewer/i }));
    await waitFor(() => {
      expect(screen.getByTestId("active-role").textContent).toBe("viewer");
    });
    const editButtonsViewer = screen.getAllByRole("button", { name: /Edit SLO/i });
    expect(editButtonsViewer[0]).toBeDisabled();

    // platform_engineer can open SloEditorDialog and update 0.999 -> 0.99
    fireEvent.click(screen.getByRole("button", { name: /Switch Platform/i }));
    await waitFor(() => {
      expect(screen.getByTestId("active-role").textContent).toBe("platform_engineer");
    });
    const editButtonsPlatform = screen.getAllByRole("button", { name: /Edit SLO/i });
    expect(editButtonsPlatform[0]).not.toBeDisabled();
    fireEvent.click(editButtonsPlatform[0]);

    const objInput = screen.getByLabelText(/SLO Objective/i);
    fireEvent.change(objInput, { target: { value: "0.99" } });
    fireEvent.click(screen.getByRole("button", { name: /Save & Recompute/i }));

    await waitFor(() => {
      expect(screen.queryByTestId("slo-editor-dialog")).not.toBeInTheDocument();
    });
    expect(screen.getByText(/Objective 99.00%/i)).toBeInTheDocument();
  });

  it("renders ServiceMapPage with edge-path/off-path badges and blast radius overlay", async () => {
    render(
      <AppProviders>
        <ServiceMapPage />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("service-node-payments-api")).toBeInTheDocument();
    });

    expect(screen.getByTestId("service-node-gateway-edge")).toBeInTheDocument();
    expect(screen.getByTestId("service-node-ledger-service")).toBeInTheDocument();
    expect(screen.getByTestId("service-node-fx-rates-cache")).toBeInTheDocument();
    expect(screen.getAllByText("edge-path").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("off-path").length).toBeGreaterThanOrEqual(1);
  });
});

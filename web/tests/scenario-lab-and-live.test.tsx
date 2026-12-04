import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AppProviders } from "@/app/providers";
import { ExtensionsPage } from "@/features/extensions/ExtensionsPage";
import { NotificationsPage } from "@/features/notifications/NotificationsPage";
import { ScenarioLabPage } from "@/features/scenario-lab/ScenarioLabPage";
import { useAuth } from "@/lib/auth-context";

function ExtensionsHarness() {
  const { switchRole } = useAuth();
  return (
    <div>
      <button type="button" onClick={() => void switchRole("security_reviewer")}>
        Switch Security Reviewer
      </button>
      <ExtensionsPage />
    </div>
  );
}

describe("F06 Scenario Lab, Notifications & Extensions", () => {
  it("triggers POST /replay for Scenario A and preserves prior runs", async () => {
    render(
      <AppProviders>
        <ScenarioLabPage />
      </AppProviders>,
    );

    fireEvent.click(screen.getByTestId("run-replay-btn"));
    await waitFor(() => {
      expect(screen.getByText(/RUN-A-/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByTestId("run-replay-btn"));
    await waitFor(() => {
      expect(screen.getAllByText(/RUN-A-/i).length).toBe(2);
    });
  });

  it("hides /security/events for non-security_reviewer and handles disabled P1 extensions", async () => {
    render(
      <AppProviders>
        <ExtensionsHarness />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getAllByText(/Extension disabled \/ pending/i).length).toBeGreaterThanOrEqual(
        5,
      );
    });
    expect(screen.getByText(/Access restricted: switch to/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Switch Security Reviewer/i }));
    await waitFor(() => {
      expect(screen.getByText(/E05A_DLP_ALLOW/i)).toBeInTheDocument();
    });
  });

  it("renders NotificationsPage outbox items", async () => {
    render(
      <AppProviders>
        <NotificationsPage />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getByText(/incident_detected/i)).toBeInTheDocument();
    });
  });
});

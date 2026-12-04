import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "@/app/App";
import { AppProviders } from "@/app/providers";
import { StateBoundary } from "@/components/StateViews";
import { getAuthToken } from "@/lib/api-client";
import { formatBstTimestamp } from "@/lib/time";

describe("F01a Web Foundation Shell", () => {
  it("formats UTC ISO timestamps into BST (+06:00)", () => {
    expect(formatBstTimestamp("2026-12-02T20:01:00Z")).toBe(
      "2026-12-03 02:01:00 BST (+06:00)",
    );
  });

  it("renders all navigation links and switches demo role with auth token update", async () => {
    render(
      <AppProviders>
        <App />
      </AppProviders>,
    );

    expect(screen.getByText("CHA-BAGAN OPS AI")).toBeInTheDocument();
    expect(screen.getByText("Overview")).toBeInTheDocument();
    expect(screen.getByText("Scenario Lab")).toBeInTheDocument();
    expect(screen.getByTestId("active-role-badge")).toHaveTextContent("sre-demo (sre)");

    const selector = screen.getByLabelText("Switch demo role");
    fireEvent.change(selector, { target: { value: "platform_engineer" } });

    await waitFor(() => {
      expect(screen.getByTestId("active-role-badge")).toHaveTextContent(
        "platform-demo (platform_engineer)",
      );
    });
    expect(getAuthToken()).toContain("platform_engineer");
  });

  it("renders explicit degraded banner and loading/error state views", () => {
    render(
      <StateBoundary
        loading={false}
        empty={false}
        error={{ message: "DEPENDENCY_UNAVAILABLE", detail: "LLM unreachable" }}
        degradedReason="503 DEPENDENCY_UNAVAILABLE: Telemetry collector offline"
      >
        <div>Data</div>
      </StateBoundary>,
    );

    expect(screen.getByTestId("degraded-banner")).toHaveTextContent(
      "503 DEPENDENCY_UNAVAILABLE",
    );
    expect(screen.getByText("DEPENDENCY_UNAVAILABLE")).toBeInTheDocument();
  });
});

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AppProviders } from "@/app/providers";
import { EvidenceTabs } from "@/features/incidents/EvidenceTabs";
import { IncidentDetailPage } from "@/features/incidents/IncidentDetailPage";
import { IncidentsListPage } from "@/features/incidents/IncidentsListPage";

describe("F03 Incidents List, Detail & Evidence Explorer", () => {
  it("renders IncidentsListPage with severity, status, and BST timestamps", async () => {
    render(
      <AppProviders>
        <IncidentsListPage />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("incident-row-INC-001")).toBeInTheDocument();
    });
    expect(screen.getByText(/BST \(UTC\+6\)/i)).toBeInTheDocument();
  });

  it("renders IncidentDetailPage with attribution diff, ruled_out, 4 sources, and decline -> NEEDS_REVIEW", async () => {
    render(
      <AppProviders>
        <IncidentDetailPage />
      </AppProviders>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("attribution-panel")).toBeInTheDocument();
    });

    expect(screen.getByText(/DestinationRule\/ledger-service/i)).toBeInTheDocument();
    expect(screen.getByText(/Ruled-out Alternatives/i)).toBeInTheDocument();
    expect(screen.getByText(/^source: git$/i)).toBeInTheDocument();
    expect(screen.getByText(/^source: gitops$/i)).toBeInTheDocument();
    expect(screen.getByText(/^source: k8s_audit$/i)).toBeInTheDocument();
    expect(screen.getByText(/^source: feature_flag$/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Decline \(NEEDS_REVIEW\)/i }));
    await waitFor(() => {
      expect(screen.getByTestId("attribution-feedback").textContent).toContain("NEEDS_REVIEW");
    });
  });

  it("renders explicit gaps banner when a telemetry backend has a gap", () => {
    render(
      <EvidenceTabs
        observations={undefined}
        queryRecords={[]}
        gaps={[
          {
            gap_type: "BACKEND_UNAVAILABLE",
            backend: "tempo",
            description: "Tempo query timed out",
            degraded: true,
            recoverable: true,
          },
        ]}
        revisions={[]}
        sourcesSearched={["git", "gitops", "k8s_audit", "feature_flag"]}
      />,
    );

    expect(screen.getByTestId("evidence-gaps-banner")).toBeInTheDocument();
    expect(screen.getByText(/Tempo query timed out/i)).toBeInTheDocument();
  });
});

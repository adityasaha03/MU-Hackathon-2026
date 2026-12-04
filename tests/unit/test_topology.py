"""Unit tests for Kolapata Pay topology traversal, identity guard, and Case O grouping."""

from __future__ import annotations

import pytest
from app.core.domain.errors import NotFoundError
from app.core.domain.models import ServiceNode
from app.core.policies.severity import resolve_exact_service
from app.core.stages.correlate_blast import (
    AlertSignal,
    correlate_alert_storm,
    traverse_impacted_services,
)


def _baseline_topology() -> dict[str, ServiceNode]:
    return {
        "gateway-edge": ServiceNode(
            id="gateway-edge",
            name="Gateway Edge",
            owning_team="TEAM-EDGE",
            on_edge_path=True,
            dependencies=("payments-api",),
        ),
        "payments-api": ServiceNode(
            id="payments-api",
            name="Payments API",
            owning_team="TEAM-PAYMENTS",
            on_edge_path=True,
            dependencies=("ledger-service", "kyc-service", "fx-rates-service"),
        ),
        "ledger-service": ServiceNode(
            id="ledger-service",
            name="Ledger Service",
            owning_team="TEAM-LEDGER",
            on_edge_path=True,
        ),
        "kyc-service": ServiceNode(
            id="kyc-service",
            name="KYC Service",
            owning_team="TEAM-KYC",
            on_edge_path=True,
        ),
        "fx-rates-service": ServiceNode(
            id="fx-rates-service",
            name="FX Rates Service",
            owning_team="TEAM-FX",
            on_edge_path=True,
        ),
        "fx-rates-cache": ServiceNode(
            id="fx-rates-cache",
            name="FX Rates Cache",
            owning_team="TEAM-FX",
            on_edge_path=False,
        ),
        "settlement-service": ServiceNode(
            id="settlement-service",
            name="Settlement Service",
            owning_team="TEAM-LEDGER",
            on_edge_path=False,
        ),
        "notification-service": ServiceNode(
            id="notification-service",
            name="Notification Service",
            owning_team="TEAM-NOTIFY",
            on_edge_path=False,
        ),
    }


def test_directed_traversal_never_expands_by_team_or_fx_similarity() -> None:
    """Blast radius for fx-rates-service excludes fx-rates-cache and settlement-service."""
    topo = _baseline_topology()
    impacted = traverse_impacted_services("fx-rates-service", topo)
    assert impacted == ("fx-rates-service", "gateway-edge", "payments-api")
    assert "fx-rates-cache" not in impacted
    assert "settlement-service" not in impacted


def test_exact_service_identity_rejects_fuzzy_or_unknown() -> None:
    """resolve_exact_service distinguishes fx-rates-service from fx-rates-cache."""
    topo = _baseline_topology()
    assert resolve_exact_service("fx-rates-service", topo).id == "fx-rates-service"
    assert resolve_exact_service("fx-rates-cache", topo).id == "fx-rates-cache"
    with pytest.raises(NotFoundError):
        resolve_exact_service("fx-rates", topo)


def test_case_o_22_service_alert_storm_correlates_to_one_upstream_incident() -> None:
    """Case O: 15 alerting services in a 22-service topology correlate into 1 root incident."""
    topo = _baseline_topology()
    # Add 14 downstream/edge consumers depending on payments-api (total 22 services)
    for i in range(1, 15):
        sid = f"checkout-channel-{i:02d}"
        topo[sid] = ServiceNode(
            id=sid,
            name=sid,
            owning_team="TEAM-CHANNELS",
            on_edge_path=True,
            dependencies=("payments-api",),
        )
    assert len(topo) == 22

    alerts = [
        AlertSignal(alert_id=f"ALT-{i:02d}", service=f"checkout-channel-{i:02d}", symptom="503")
        for i in range(1, 15)
    ]
    alerts.append(AlertSignal(alert_id="ALT-15", service="payments-api", symptom="503"))

    groups = correlate_alert_storm(alerts, topo)
    assert len(groups) == 1
    assert len(groups[0].alert_ids) == 15
    assert groups[0].root_service == "payments-api"

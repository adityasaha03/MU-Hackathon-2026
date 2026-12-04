"""Explainable severity rules and exact service identity guard (R3, REQ-001, REQ-006)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.core.domain.enums import Severity
from app.core.domain.errors import NotFoundError
from app.core.domain.models import BlastRadius, ServiceNode, SLOResult


@dataclass(frozen=True, slots=True)
class PodStatus:
    """Normalized pod readiness snapshot for subset degradation checks (Case E)."""

    pod_name: str
    service: str
    ready: bool
    phase: str = "Running"
    restarts: int = 0


def resolve_exact_service(
    service_id: str,
    topology: Mapping[str, ServiceNode],
) -> ServiceNode:
    """Resolve service by exact ID only; never fuzzy-match fx-rates-service vs fx-rates-cache."""
    node = topology.get(service_id)
    if node is None:
        raise NotFoundError(
            f"Unknown service '{service_id}'",
            f"Service '{service_id}' not found in topology; fuzzy name matching is forbidden.",
        )
    return node


def assign_severity(
    slo_result: SLOResult | None,
    blast_radius: BlastRadius | None,
    *,
    attribution_confirmed: bool,
    pod_statuses: Sequence[PodStatus] = (),
    slow_routes: Sequence[str] = (),
    is_canary_only: bool = False,
    on_edge_path: bool = True,
) -> tuple[Severity, str]:
    """Assign explainable severity (SEV-1..SEV-3, UNATTRIBUTED) from impact and burn."""
    firing_tiers = (
        [t for t in slo_result.tier_evaluations if t.firing] if slo_result is not None else []
    )

    if firing_tiers and on_edge_path:
        tier_names = ", ".join(f"Tier {t.tier} ({t.name})" for t in firing_tiers)
        return (
            Severity.SEV_1,
            f"Edge SLO burn-rate threshold crossed on {tier_names}.",
        )

    crashed_pods = [p for p in pod_statuses if not p.ready]
    if crashed_pods:
        pod_list = ", ".join(f"{p.pod_name} ({p.phase})" for p in crashed_pods)
        return (
            Severity.SEV_2,
            f"Subset pod degradation with zero edge budget burn: {pod_list}.",
        )

    if is_canary_only:
        return (
            Severity.SEV_2,
            "Degradation isolated to canary rollout traffic; stable edge SLO unaffected.",
        )

    if slow_routes:
        routes_str = ", ".join(slow_routes)
        return (
            Severity.SEV_2,
            f"Latency degradation isolated to subset of routes ({routes_str}); "
            "availability healthy.",
        )

    if not on_edge_path:
        return (
            Severity.SEV_3,
            "Internal/off-path anomaly with zero measured user-visible impact.",
        )

    if not attribution_confirmed and (
        blast_radius is None or blast_radius.user_visible_errors == 0
    ):
        return (
            Severity.UNATTRIBUTED,
            "Insufficient evidence to attribute root cause or confirm customer impact.",
        )

    if blast_radius is not None and blast_radius.user_visible_errors > 0 and on_edge_path:
        return (
            Severity.SEV_2,
            (
                f"Limited user-visible impact ({blast_radius.user_visible_errors} errors) "
                "below Tier 1/2 edge burn threshold."
            ),
        )

    return (
        Severity.SEV_3,
        "Internal/off-path anomaly with zero measured user-visible impact.",
    )

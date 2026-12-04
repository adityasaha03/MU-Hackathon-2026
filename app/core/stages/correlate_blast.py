"""Stage 3 (correlate_blast): directed blast radius, retry amplification & Case O grouping."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from app.core.domain.enums import Severity
from app.core.domain.models import (
    Attribution,
    BlastRadius,
    RequestObservation,
    ServiceNode,
    SLOResult,
)
from app.core.policies.severity import PodStatus, assign_severity, resolve_exact_service


@dataclass(frozen=True, slots=True)
class RetryAmplification:
    """Distinct internal attempt vs user-visible error amplification metrics (Case D)."""

    user_visible_requests: int
    user_visible_errors: int
    total_attempts: int
    internal_failed_attempts: int
    internal_attempt_error_rate: Decimal
    user_visible_error_rate: Decimal
    attempts_per_failed_request: Decimal
    load_amplification_factor: Decimal
    derived_from_counters: bool


@dataclass(frozen=True, slots=True)
class AlertSignal:
    """Normalized alert signal used for Case O alert-storm correlation."""

    alert_id: str
    service: str
    symptom: str


@dataclass(frozen=True, slots=True)
class IncidentGroup:
    """Correlated group of alerts sharing one proven upstream dependency."""

    root_service: str
    alert_ids: tuple[str, ...]
    affected_services: tuple[str, ...]
    reason: str


def traverse_impacted_services(
    root_service: str,
    topology: Mapping[str, ServiceNode],
    *,
    include_upstream_callers: bool = True,
) -> tuple[str, ...]:
    """Traverse directed dependency graph; never expand via team, namespace, or reverse-sibling."""
    resolve_exact_service(root_service, topology)
    impacted: set[str] = {root_service}

    # Downstream dependencies from root_service
    queue: deque[str] = deque([root_service])
    while queue:
        curr = queue.popleft()
        node = topology.get(curr)
        if node is None:
            continue
        for dep in node.dependencies:
            if dep in topology and dep not in impacted:
                impacted.add(dep)
                queue.append(dep)

    # Upstream callers that depend on root_service along directed edges
    if include_upstream_callers:
        rev_queue: deque[str] = deque([root_service])
        while rev_queue:
            target = rev_queue.popleft()
            for svc_id, node in topology.items():
                if target in node.dependencies and svc_id not in impacted:
                    impacted.add(svc_id)
                    rev_queue.append(svc_id)

    return tuple(sorted(impacted))


def compute_retry_amplification(
    requests: Sequence[RequestObservation],
    *,
    upstream_rq_total: int | None = None,
    upstream_rq_retry: int | None = None,
    upstream_rq_failed: int | None = None,
    unique_failed_requests: int | None = None,
) -> RetryAmplification:
    """Compute attempts/failed-req and load amplification without double-charging budget."""
    if upstream_rq_total is not None and upstream_rq_retry is not None:
        base_requests = max(1, upstream_rq_total - upstream_rq_retry)
        failed_attempts = upstream_rq_failed or upstream_rq_retry
        user_failed = (
            unique_failed_requests if unique_failed_requests is not None else failed_attempts
        )
        attempt_rate = Decimal(failed_attempts) / Decimal(max(1, upstream_rq_total))
        user_rate = Decimal(user_failed) / Decimal(base_requests)
        attempts_per_fail = (
            Decimal(failed_attempts) / Decimal(user_failed) if user_failed > 0 else Decimal("0")
        )
        load_amp = Decimal(upstream_rq_total) / Decimal(base_requests)
        return RetryAmplification(
            user_visible_requests=base_requests,
            user_visible_errors=user_failed,
            total_attempts=upstream_rq_total,
            internal_failed_attempts=failed_attempts,
            internal_attempt_error_rate=attempt_rate,
            user_visible_error_rate=user_rate,
            attempts_per_failed_request=attempts_per_fail,
            load_amplification_factor=load_amp,
            derived_from_counters=True,
        )

    total_attempts = len(requests)
    retry_attempts = sum(1 for r in requests if r.is_retry_attempt or r.attempt_number > 1)
    failed_attempts = sum(1 for r in requests if r.status_code >= 500 or r.outcome != "success")

    by_req: dict[str, list[RequestObservation]] = {}
    for req in requests:
        by_req.setdefault(req.request_id, []).append(req)

    unique_total = max(1, len(by_req)) if by_req else max(1, total_attempts - retry_attempts)
    unique_failed = sum(
        1
        for obs_list in by_req.values()
        if all(o.status_code >= 500 or o.outcome != "success" for o in obs_list)
    )

    attempt_rate = (
        Decimal(failed_attempts) / Decimal(total_attempts) if total_attempts > 0 else Decimal("0")
    )
    user_rate = Decimal(unique_failed) / Decimal(unique_total) if by_req else Decimal("0")
    attempts_per_fail = (
        Decimal(failed_attempts) / Decimal(unique_failed) if unique_failed > 0 else Decimal("0")
    )
    non_retry = max(1, total_attempts - retry_attempts)
    load_amp = Decimal(total_attempts) / Decimal(non_retry) if total_attempts > 0 else Decimal("1")

    return RetryAmplification(
        user_visible_requests=len(by_req),
        user_visible_errors=unique_failed,
        total_attempts=total_attempts,
        internal_failed_attempts=failed_attempts,
        internal_attempt_error_rate=attempt_rate,
        user_visible_error_rate=user_rate,
        attempts_per_failed_request=attempts_per_fail,
        load_amplification_factor=load_amp,
        derived_from_counters=False,
    )


def correlate_alert_storm(
    alerts: Sequence[AlertSignal],
    topology: Mapping[str, ServiceNode],
) -> list[IncidentGroup]:
    """Group downstream alerts sharing one common upstream dependency (Case O)."""
    if not alerts:
        return []

    alert_services = {a.service for a in alerts if a.service in topology}
    # Find candidate root services whose upstream/downstream reach covers the most alerting services
    best_root: str | None = None
    best_covered: set[str] = set()
    best_score: tuple[int, int, int] = (-1, -1, -1)

    for svc_id in sorted(topology):
        reach = set(traverse_impacted_services(svc_id, topology, include_upstream_callers=True))
        covered = alert_services & reach
        score = (
            len(covered),
            1 if svc_id in alert_services else 0,
            len(topology[svc_id].dependencies),
        )
        if score > best_score:
            best_score = score
            best_root = svc_id
            best_covered = covered

    if best_root is None or len(best_covered) <= 1:
        return [
            IncidentGroup(
                root_service=a.service,
                alert_ids=(a.alert_id,),
                affected_services=(a.service,),
                reason=f"Standalone alert on {a.service}",
            )
            for a in alerts
        ]

    grouped_alerts = tuple(a.alert_id for a in alerts if a.service in best_covered)
    groups = [
        IncidentGroup(
            root_service=best_root,
            alert_ids=grouped_alerts,
            affected_services=tuple(sorted(best_covered)),
            reason=(
                f"Correlated {len(grouped_alerts)} alerts across {len(best_covered)} services "
                f"along directed dependency path from {best_root}."
            ),
        )
    ]
    for a in alerts:
        if a.service not in best_covered:
            groups.append(
                IncidentGroup(
                    root_service=a.service,
                    alert_ids=(a.alert_id,),
                    affected_services=(a.service,),
                    reason=f"Unrelated alert on {a.service} outside {best_root} dependency graph.",
                )
            )
    return groups


def compute_blast_radius(
    root_service: str,
    topology: Mapping[str, ServiceNode],
    slo_result: SLOResult | None,
    requests: Sequence[RequestObservation],
    *,
    pod_statuses: Sequence[PodStatus] = (),
    attributed_cause: Attribution | None = None,
    slow_routes: Sequence[str] = (),
    is_canary_only: bool = False,
) -> BlastRadius:
    """Compute full BlastRadius and explainable Severity for an incident."""
    node = resolve_exact_service(root_service, topology)
    affected_services = traverse_impacted_services(root_service, topology)
    amp = compute_retry_amplification(requests)

    affected_routes = tuple(
        sorted({r.route for r in requests if r.status_code >= 500 or r.route in slow_routes})
    )
    if not affected_routes and slow_routes:
        affected_routes = tuple(sorted(slow_routes))

    provisional = BlastRadius(
        affected_services=affected_services,
        affected_routes=affected_routes,
        affected_journeys=("checkout",) if node.on_edge_path else (),
        user_visible_errors=amp.user_visible_errors,
        internal_failed_attempts=amp.internal_failed_attempts,
        attempts_per_failed_request=amp.attempts_per_failed_request,
        load_amplification=amp.load_amplification_factor,
        severity=Severity.UNATTRIBUTED,
        severity_reason="",
    )
    sev, reason = assign_severity(
        slo_result,
        provisional,
        attribution_confirmed=attributed_cause is not None and not attributed_cause.needs_review,
        pod_statuses=pod_statuses,
        slow_routes=slow_routes,
        is_canary_only=is_canary_only,
        on_edge_path=node.on_edge_path,
    )
    return BlastRadius(
        affected_services=provisional.affected_services,
        affected_routes=provisional.affected_routes,
        affected_journeys=provisional.affected_journeys,
        user_visible_errors=provisional.user_visible_errors,
        internal_failed_attempts=provisional.internal_failed_attempts,
        attempts_per_failed_request=provisional.attempts_per_failed_request,
        load_amplification=provisional.load_amplification,
        severity=sev,
        severity_reason=reason,
    )

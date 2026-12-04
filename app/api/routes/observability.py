"""Self-observability HTTP routes: GET /metrics (Prometheus) and GET /alerts (R13, B12)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response

from app.adapters.telemetry.self_observability import SelfObservabilityRegistry
from app.api.auth import Principal, require_permission

router = APIRouter(tags=["self-observability"])


def get_observability(request: Request) -> SelfObservabilityRegistry:
    reg: SelfObservabilityRegistry | None = getattr(request.app.state, "observability", None)
    if reg is None:
        reg = SelfObservabilityRegistry(db=getattr(request.app.state, "db", None))
        request.app.state.observability = reg
    return reg


@router.get("/metrics")
async def get_prometheus_metrics(request: Request) -> Response:
    """Expose Prometheus text format metrics for API, worker queue age, stages, and LLM."""
    reg = get_observability(request)
    reg.refresh_from_db()
    return Response(
        content=reg.render_prometheus_metrics(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@router.get("/alerts")
async def get_platform_alerts(
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
) -> dict[str, Any]:
    """Return platform SLO, dead-man's switch, degraded flags, and 3 mandatory R13 alerts."""
    reg = get_observability(request)
    reg.refresh_from_db()
    slo = reg.platform_slo_snapshot()
    dms = reg.check_dead_mans_switch()
    degraded = reg.get_degraded_modes()

    alerts = reg.evaluate_alerts(
        burn_rate=float(getattr(request.app.state, "current_burn_rate", 0.0)),
        self_heal_conflicts=int(getattr(request.app.state, "self_heal_conflicts", 0)),
    )

    return {
        "platform_slo": slo,
        "platform_slo_healthy": bool(slo["healthy"]),
        "dead_mans_switch": dms,
        "dead_mans_switch_ok": bool(dms["ok"]),
        "degraded_modes": degraded,
        "degraded_flags": [f"{k}: {v}" for k, v in sorted(degraded.items())],
        "alerts": [
            {
                "id": a.id,
                "name": a.name,
                "alert_name": a.name,
                "state": a.state,
                "condition": a.condition,
                "condition_detail": a.condition_detail,
                "window": a.window,
                "recovery": a.recovery,
                "fired_at": a.fired_at.isoformat(),
                "cleared_at": a.cleared_at.isoformat() if a.cleared_at is not None else None,
                "evidence": list(a.evidence),
            }
            for a in alerts
        ],
    }

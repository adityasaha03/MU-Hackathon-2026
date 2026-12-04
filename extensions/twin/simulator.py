"""E01 SimPy Digital Twin queueing simulator & Q-011 bounded AI parameter-synthesis gate."""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Generator
from dataclasses import asdict, dataclass
from typing import Any, Literal

import simpy
from app.core.domain.enums import IncidentStatus

RiskResult = Literal["PASS", "RISK", "INCONCLUSIVE"]

TWIN_MODELED_KNOBS: dict[str, tuple[int, int]] = {
    "maxConnections": (1, 10_000),
    "http1MaxPendingRequests": (1, 10_000),
    "rate_limit_rps": (1, 100_000),
    "retry_attempts": (0, 5),
    "timeout_ms": (50, 30_000),
}


@dataclass(frozen=True, slots=True)
class TwinParams:
    """Queueing model parameters for Kolapata Pay Digital Twin."""

    arrival_rps: float = 80.0
    max_connections: int = 200
    max_pending_requests: int = 1024
    db_capacity: int = 100
    service_time_ms: float = 12.0
    retry_attempts: int = 1
    timeout_ms: float = 500.0


@dataclass(frozen=True, slots=True)
class TwinMetrics:
    """Observed metrics from a single SimPy simulation run."""

    total_arrivals: int
    completed: int
    overflow_503: int
    timeout_504: int
    error_rate: float
    p99_latency_ms: float


@dataclass(frozen=True, slots=True)
class TwinReport:
    """Read-only E01 Digital Twin comparison report (always flagged simulated=True)."""

    risk_result: RiskResult
    simulated: bool
    input_digest: str
    baseline_metrics: TwinMetrics
    candidate_metrics: TwinMetrics
    assumptions: tuple[str, ...]
    seeds: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class SynthesisGateDecision:
    """Q-011 bounded AI parameter-synthesis gating outcome."""

    allowed: bool
    ai_synthesized: bool
    requires_human_approval: bool
    next_status: IncidentStatus
    reason: str
    twin_report: TwinReport | None = None


def _run_simpy(params: TwinParams, *, seed: int, duration_sec: float) -> TwinMetrics:
    rng = random.Random(seed)
    env = simpy.Environment()
    conn_pool = simpy.Resource(env, capacity=max(1, params.max_connections))
    db_pool = simpy.Resource(env, capacity=max(1, params.db_capacity))

    stats = {"arrivals": 0, "completed": 0, "overflow": 0, "timeout": 0}
    latencies: list[float] = []

    def handle_request() -> Generator[simpy.Event, Any, None]:
        start = env.now
        pending = len(conn_pool.queue)
        if pending >= params.max_pending_requests:
            stats["overflow"] += 1
            return

        with conn_pool.request() as req:
            timeout_sec = params.timeout_ms / 1000.0
            res = yield req | env.timeout(timeout_sec)
            if req not in res:
                stats["timeout"] += 1
                return

            with db_pool.request() as db_req:
                db_res = yield db_req | env.timeout(timeout_sec)
                if db_req not in db_res:
                    stats["timeout"] += 1
                    return
                svc_sec = rng.expovariate(1000.0 / max(1.0, params.service_time_ms))
                yield env.timeout(svc_sec)
                stats["completed"] += 1
                latencies.append((env.now - start) * 1000.0)

    def arrival_generator() -> Any:
        while env.now < duration_sec:
            inter_arrival = rng.expovariate(max(0.1, params.arrival_rps))
            yield env.timeout(inter_arrival)
            if env.now >= duration_sec:
                break
            stats["arrivals"] += 1
            env.process(handle_request())

    env.process(arrival_generator())
    env.run(until=duration_sec + 1.0)

    total = max(1, stats["arrivals"])
    err_count = stats["overflow"] + stats["timeout"]
    error_rate = round(err_count / total, 6)
    sorted_lat = sorted(latencies)
    p99 = sorted_lat[min(len(sorted_lat) - 1, int(0.99 * len(sorted_lat)))] if sorted_lat else 0.0

    return TwinMetrics(
        total_arrivals=stats["arrivals"],
        completed=stats["completed"],
        overflow_503=stats["overflow"],
        timeout_504=stats["timeout"],
        error_rate=error_rate,
        p99_latency_ms=round(p99, 2),
    )


def simulate_plan(
    baseline: TwinParams,
    candidate: TwinParams,
    *,
    seed: int = 42,
    duration_sec: float = 10.0,
) -> TwinReport:
    """Run read-only SimPy baseline vs candidate simulation; never authorizes execution."""
    base_metrics = _run_simpy(baseline, seed=seed, duration_sec=duration_sec)
    cand_metrics = _run_simpy(candidate, seed=seed, duration_sec=duration_sec)

    if cand_metrics.total_arrivals == 0:
        risk: RiskResult = "INCONCLUSIVE"
    elif cand_metrics.error_rate <= 0.01 and cand_metrics.error_rate <= base_metrics.error_rate:
        risk = "PASS"
    else:
        risk = "RISK"

    digest = hashlib.sha256(
        json.dumps(
            {
                "baseline": asdict(baseline),
                "candidate": asdict(candidate),
                "seed": seed,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    return TwinReport(
        risk_result=risk,
        simulated=True,
        input_digest=digest,
        baseline_metrics=base_metrics,
        candidate_metrics=cand_metrics,
        assumptions=(
            "Poisson arrivals",
            "Exponential DB service time",
            "Finite Envoy pending queue before fast 503",
        ),
        seeds=(seed,),
    )


def evaluate_ai_parameter_synthesis(
    *,
    twin_enabled: bool,
    ai_parameter_synthesis: bool,
    proposed_knob: str,
    proposed_value: int,
    baseline: TwinParams,
    seed: int = 42,
) -> SynthesisGateDecision:
    """Q-011 gate: bounded AI numeric synthesis validated via SimPy Twin before human approval."""
    if not twin_enabled or not ai_parameter_synthesis:
        return SynthesisGateDecision(
            allowed=False,
            ai_synthesized=True,
            requires_human_approval=False,
            next_status=IncidentStatus.NEEDS_REVIEW,
            reason="E01 AI parameter synthesis is disabled by config/extensions.yaml.",
        )

    bounds = TWIN_MODELED_KNOBS.get(proposed_knob)
    if bounds is None:
        return SynthesisGateDecision(
            allowed=False,
            ai_synthesized=True,
            requires_human_approval=False,
            next_status=IncidentStatus.ESCALATED,
            reason=f"Knob '{proposed_knob}' is not a Twin-modeled numeric parameter.",
        )

    low, high = bounds
    if not (low <= proposed_value <= high):
        return SynthesisGateDecision(
            allowed=False,
            ai_synthesized=True,
            requires_human_approval=False,
            next_status=IncidentStatus.ESCALATED,
            reason=f"Proposed value {proposed_value} out of safe bounds [{low}, {high}].",
        )

    cand = TwinParams(
        arrival_rps=baseline.arrival_rps,
        max_connections=(
            proposed_value if proposed_knob == "maxConnections" else baseline.max_connections
        ),
        max_pending_requests=(
            proposed_value
            if proposed_knob == "http1MaxPendingRequests"
            else baseline.max_pending_requests
        ),
        db_capacity=baseline.db_capacity,
        service_time_ms=baseline.service_time_ms,
        retry_attempts=(
            proposed_value if proposed_knob == "retry_attempts" else baseline.retry_attempts
        ),
        timeout_ms=(
            float(proposed_value) if proposed_knob == "timeout_ms" else baseline.timeout_ms
        ),
    )

    report = simulate_plan(baseline, cand, seed=seed)
    if report.risk_result == "PASS":
        return SynthesisGateDecision(
            allowed=True,
            ai_synthesized=True,
            requires_human_approval=True,  # Mandatory even at L3 (Q-011)
            next_status=IncidentStatus.AWAITING_APPROVAL,
            reason="SimPy Twin PASS: routed to AWAITING_APPROVAL for mandatory human sign-off.",
            twin_report=report,
        )

    return SynthesisGateDecision(
        allowed=False,
        ai_synthesized=True,
        requires_human_approval=False,
        next_status=IncidentStatus.ESCALATED,
        reason=f"SimPy Twin returned {report.risk_result}; escalating to human developer.",
        twin_report=report,
    )

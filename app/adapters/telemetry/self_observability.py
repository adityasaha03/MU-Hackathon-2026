"""R13 self-observability: OTel-compatible spans, metrics, platform SLO & 3 alerts."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import text

from app.adapters.storage.postgres import PostgresDatabase

_log = structlog.get_logger("chabagan.self_observability")


@dataclass(frozen=True, slots=True)
class StageSpan:
    """Recorded OTel-compatible span for a pipeline stage, tool call, or LLM call."""

    trace_id: str
    span_id: str
    kind: str  # stage | tool | llm
    name: str
    incident_id: str | None
    started_at: datetime
    duration_ms: float
    status: str = "OK"
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class SelfAlertState:
    """State machine for one of the 3 mandatory R13 platform alerts."""

    id: str
    name: str
    state: str  # CLEARED | FIRING
    condition: str
    condition_detail: str
    window: str
    recovery: str
    fired_at: datetime
    cleared_at: datetime | None
    evidence: list[str] = field(default_factory=list)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class SelfObservabilityRegistry:
    """Thread-safe self-observability collector, platform SLO tracker, and alert engine."""

    def __init__(
        self,
        db: PostgresDatabase | None = None,
        *,
        slo_target: float = 0.995,
    ) -> None:
        self._db = db
        self._slo_target = slo_target
        self._lock = threading.Lock()
        self.spans: list[StageSpan] = []

        self.http_requests_total: int = 0
        self.http_errors_5xx_total: int = 0
        self.http_latency_ms_sum: float = 0.0
        self.stage_durations_ms: dict[str, float] = {}
        self.stage_counts: dict[str, int] = {}
        self.llm_calls_total: int = 0
        self.llm_errors_total: int = 0
        self.llm_tokens_total: int = 0
        self.worker_queue_age_seconds: int = 0
        self.worker_queue_depth: int = 0

        now = datetime.now(UTC)
        self._heartbeats: dict[str, datetime] = {"api": now}
        self._degraded: dict[str, str] = {}

        self._alerts: dict[str, SelfAlertState] = {
            "burn_threshold": SelfAlertState(
                id="ALT-BURN-THRESHOLD",
                name="burn_threshold",
                state="CLEARED",
                condition="tier1_burn_rate > 14.4",
                condition_detail="Edge SLO burn rate within 14.4x threshold.",
                window="1h+5m",
                recovery="burn_rate <= 14.4 for 5m window",
                fired_at=now,
                cleared_at=now,
                evidence=[],
            ),
            "worker_stall_queue_age": SelfAlertState(
                id="ALT-WORKER-STALL",
                name="worker_stall_queue_age",
                state="CLEARED",
                condition="oldest_outbox_job_age_sec > 60 OR worker_heartbeat_stale",
                condition_detail="Worker queue age and heartbeat within SLA (<= 60s).",
                window="60s",
                recovery="oldest_outbox_job_age_sec <= 60 and worker heartbeat fresh",
                fired_at=now,
                cleared_at=now,
                evidence=[],
            ),
            "self_heal_conflict": SelfAlertState(
                id="ALT-SELF-HEAL-CONFLICT",
                name="self_heal_conflict",
                state="CLEARED",
                condition="direct_write_self_heal_conflicts > 0",
                condition_detail="No active GitOps self-heal direct-write conflicts.",
                window="5m",
                recovery="routed through Git PR Saga and conflicts == 0",
                fired_at=now,
                cleared_at=now,
                evidence=[],
            ),
        }

    @contextmanager
    def trace_stage(
        self,
        stage: str,
        *,
        incident_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> Iterator[StageSpan]:
        """Emit an OTel-compatible span and structured JSON log for a pipeline stage."""
        with self._trace("stage", stage, incident_id=incident_id, attributes=attributes) as span:
            yield span

    @contextmanager
    def trace_call(
        self,
        kind: str,
        name: str,
        *,
        incident_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> Iterator[StageSpan]:
        """Emit an OTel-compatible span and structured log for a tool or LLM call."""
        with self._trace(kind, name, incident_id=incident_id, attributes=attributes) as span:
            yield span

    @contextmanager
    def _trace(
        self,
        kind: str,
        name: str,
        *,
        incident_id: str | None,
        attributes: dict[str, Any] | None,
    ) -> Iterator[StageSpan]:
        trace_id = uuid.uuid4().hex
        span_id = uuid.uuid4().hex[:16]
        started = datetime.now(UTC)
        t0 = time.perf_counter()
        status_str = "OK"
        try:
            holder = StageSpan(
                trace_id=trace_id,
                span_id=span_id,
                kind=kind,
                name=name,
                incident_id=incident_id,
                started_at=started,
                duration_ms=0.0,
                status="OK",
                attributes=dict(attributes or {}),
            )
            yield holder
        except Exception:
            status_str = "ERROR"
            raise
        finally:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            final_span = StageSpan(
                trace_id=trace_id,
                span_id=span_id,
                kind=kind,
                name=name,
                incident_id=incident_id,
                started_at=started,
                duration_ms=round(elapsed_ms, 3),
                status=status_str,
                attributes=dict(attributes or {}),
            )
            with self._lock:
                self.spans.append(final_span)
                if len(self.spans) > 1000:
                    self.spans = self.spans[-1000:]
                self.stage_durations_ms[name] = self.stage_durations_ms.get(name, 0.0) + elapsed_ms
                self.stage_counts[name] = self.stage_counts.get(name, 0) + 1
            _log.info(
                "otel_span",
                trace_id=trace_id,
                span_id=span_id,
                kind=kind,
                name=name,
                incident_id=incident_id,
                duration_ms=round(elapsed_ms, 3),
                status=status_str,
            )

    def record_http_request(
        self,
        *,
        method: str,
        path: str,
        status_code: int,
        duration_ms: float,
    ) -> None:
        with self._lock:
            self.http_requests_total += 1
            self.http_latency_ms_sum += duration_ms
            if status_code >= 500:
                self.http_errors_5xx_total += 1
        _log.debug(
            "http_request_observed",
            method=method,
            path=path,
            status_code=status_code,
            duration_ms=round(duration_ms, 3),
        )

    def record_llm_call(
        self,
        *,
        adapter: str,
        succeeded: bool,
        duration_ms: float,
        tokens: int = 0,
    ) -> None:
        with self._lock:
            self.llm_calls_total += 1
            self.llm_tokens_total += max(0, tokens)
            if not succeeded:
                self.llm_errors_total += 1
            self.stage_durations_ms[f"llm:{adapter}"] = (
                self.stage_durations_ms.get(f"llm:{adapter}", 0.0) + duration_ms
            )

    def record_heartbeat(self, component: str, *, now: datetime | None = None) -> None:
        ts = _ensure_utc(now or datetime.now(UTC))
        with self._lock:
            self._heartbeats[component] = ts

    def set_degraded(self, component: str, reason: str) -> None:
        with self._lock:
            self._degraded[component] = reason

    def clear_degraded(self, component: str) -> None:
        with self._lock:
            self._degraded.pop(component, None)

    def refresh_from_db(self) -> None:
        """Load latest worker heartbeat and queue age from Postgres when available."""
        if self._db is None:
            return
        try:
            with self._db.connection() as conn:
                hb = conn.execute(
                    text(
                        """
                        SELECT worker_id, last_seen_at, queue_depth, oldest_job_age_sec
                        FROM worker_heartbeats
                        ORDER BY last_seen_at DESC
                        LIMIT 1
                        """
                    )
                ).first()
                if hb is not None:
                    m = hb._mapping
                    self.record_heartbeat("worker", now=_ensure_utc(m["last_seen_at"]))
                    with self._lock:
                        self.worker_queue_depth = int(m["queue_depth"])
                        self.worker_queue_age_seconds = int(m["oldest_job_age_sec"])
        except Exception as exc:
            self.set_degraded("postgres", f"DB heartbeat query failed: {type(exc).__name__}")

    def check_dead_mans_switch(
        self,
        *,
        max_age_seconds: int = 60,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = _ensure_utc(now or datetime.now(UTC))
        with self._lock:
            components: dict[str, dict[str, Any]] = {}
            all_ok = True
            for comp, last_seen in self._heartbeats.items():
                age_sec = max(0.0, (ts - last_seen).total_seconds())
                fresh = age_sec <= max_age_seconds
                if not fresh:
                    all_ok = False
                components[comp] = {
                    "last_seen_at": last_seen.isoformat(),
                    "age_seconds": round(age_sec, 2),
                    "fresh": fresh,
                }
        return {
            "ok": all_ok,
            "max_age_seconds": max_age_seconds,
            "components": components,
        }

    def platform_slo_snapshot(self) -> dict[str, Any]:
        with self._lock:
            total = self.http_requests_total
            errs = self.http_errors_5xx_total
            avail = ((total - errs) / total) if total > 0 else 1.0
            budget_total = 1.0 - self._slo_target
            consumed = max(0.0, (1.0 - avail) / budget_total) if budget_total > 0 else 0.0
            remaining = max(0.0, 1.0 - consumed)
            healthy = avail >= self._slo_target
            avg_ms = (self.http_latency_ms_sum / total) if total > 0 else 0.0
        return {
            "target": self._slo_target,
            "availability": round(avail, 6),
            "total_requests": total,
            "errors_5xx": errs,
            "avg_latency_ms": round(avg_ms, 3),
            "error_budget_remaining": round(remaining, 6),
            "healthy": healthy,
        }

    def _persist_alert_transition(self, alert: SelfAlertState) -> None:
        if self._db is None:
            return
        try:
            with self._db.transaction() as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO self_alerts (
                            id, alert_name, state, condition_detail, fired_at, cleared_at
                        )
                        VALUES (
                            :id, :alert_name, :state, :detail, :fired_at, :cleared_at
                        )
                        ON CONFLICT (id) DO UPDATE
                            SET state = EXCLUDED.state,
                                condition_detail = EXCLUDED.condition_detail,
                                fired_at = EXCLUDED.fired_at,
                                cleared_at = EXCLUDED.cleared_at
                        """
                    ),
                    {
                        "id": alert.id,
                        "alert_name": alert.name,
                        "state": alert.state,
                        "detail": alert.condition_detail,
                        "fired_at": alert.fired_at,
                        "cleared_at": alert.cleared_at,
                    },
                )
        except Exception:
            pass

    def _transition_alert(
        self,
        key: str,
        *,
        should_fire: bool,
        detail: str,
        evidence: list[str],
        now: datetime,
    ) -> None:
        with self._lock:
            alert = self._alerts[key]
            prev = alert.state
            if should_fire:
                if prev != "FIRING":
                    alert.state = "FIRING"
                    alert.fired_at = now
                    alert.cleared_at = None
                alert.condition_detail = detail
                alert.evidence = list(evidence)
            else:
                if prev == "FIRING":
                    alert.state = "CLEARED"
                    alert.cleared_at = now
                alert.condition_detail = detail
                alert.evidence = list(evidence)
            snapshot = SelfAlertState(
                id=alert.id,
                name=alert.name,
                state=alert.state,
                condition=alert.condition,
                condition_detail=alert.condition_detail,
                window=alert.window,
                recovery=alert.recovery,
                fired_at=alert.fired_at,
                cleared_at=alert.cleared_at,
                evidence=list(alert.evidence),
            )
        if prev != snapshot.state:
            self._persist_alert_transition(snapshot)

    def evaluate_alerts(
        self,
        *,
        burn_rate: float = 0.0,
        queue_age_seconds: int | None = None,
        self_heal_conflicts: int = 0,
        evidence: dict[str, list[str]] | None = None,
        now: datetime | None = None,
    ) -> list[SelfAlertState]:
        """Evaluate all 3 mandatory R13 alerts and record firing/clearing transitions."""
        ts = _ensure_utc(now or datetime.now(UTC))
        ev_map = evidence or {}
        dms = self.check_dead_mans_switch(now=ts)
        with self._lock:
            q_age = (
                queue_age_seconds
                if queue_age_seconds is not None
                else self.worker_queue_age_seconds
            )

        self._transition_alert(
            "burn_threshold",
            should_fire=burn_rate > 14.4,
            detail=(
                f"Burn rate {burn_rate:.2f}x > 14.4x threshold."
                if burn_rate > 14.4
                else f"Edge SLO burn rate {burn_rate:.2f}x within 14.4x threshold."
            ),
            evidence=ev_map.get("burn_threshold", []),
            now=ts,
        )

        worker_stalled = (q_age > 60) or (not dms["ok"])
        self._transition_alert(
            "worker_stall_queue_age",
            should_fire=worker_stalled,
            detail=(
                f"Worker stalled or queue age {q_age}s > 60s (dms_ok={dms['ok']})."
                if worker_stalled
                else f"Worker queue age {q_age}s <= 60s and heartbeats fresh."
            ),
            evidence=ev_map.get("worker_stall_queue_age", []),
            now=ts,
        )

        self._transition_alert(
            "self_heal_conflict",
            should_fire=self_heal_conflicts > 0,
            detail=(
                f"{self_heal_conflicts} self-heal direct-write conflict(s) detected."
                if self_heal_conflicts > 0
                else "No active GitOps self-heal direct-write conflicts."
            ),
            evidence=ev_map.get("self_heal_conflict", []),
            now=ts,
        )

        with self._lock:
            return [
                SelfAlertState(
                    id=a.id,
                    name=a.name,
                    state=a.state,
                    condition=a.condition,
                    condition_detail=a.condition_detail,
                    window=a.window,
                    recovery=a.recovery,
                    fired_at=a.fired_at,
                    cleared_at=a.cleared_at,
                    evidence=list(a.evidence),
                )
                for a in self._alerts.values()
            ]

    def get_degraded_modes(self) -> dict[str, str]:
        with self._lock:
            return dict(self._degraded)

    def render_prometheus_metrics(self) -> str:
        """Render Prometheus text format metrics (GET /metrics)."""
        slo = self.platform_slo_snapshot()
        with self._lock:
            lines = [
                "# HELP chabagan_api_requests_total Total HTTP requests handled by FastAPI.",
                "# TYPE chabagan_api_requests_total counter",
                f"chabagan_api_requests_total {self.http_requests_total}",
                "# HELP chabagan_api_errors_total Total HTTP 5xx responses.",
                "# TYPE chabagan_api_errors_total counter",
                f"chabagan_api_errors_total {self.http_errors_5xx_total}",
                "# HELP chabagan_api_latency_ms_sum Cumulative HTTP request duration in ms.",
                "# TYPE chabagan_api_latency_ms_sum counter",
                f"chabagan_api_latency_ms_sum {self.http_latency_ms_sum:.3f}",
                "# HELP chabagan_worker_queue_age_seconds Oldest pending outbox job age in sec.",
                "# TYPE chabagan_worker_queue_age_seconds gauge",
                f"chabagan_worker_queue_age_seconds {self.worker_queue_age_seconds}",
                "# HELP chabagan_worker_queue_depth Number of pending/leased outbox jobs.",
                "# TYPE chabagan_worker_queue_depth gauge",
                f"chabagan_worker_queue_depth {self.worker_queue_depth}",
                "# HELP chabagan_llm_calls_total Total reasoning LLM calls.",
                "# TYPE chabagan_llm_calls_total counter",
                f"chabagan_llm_calls_total {self.llm_calls_total}",
                "# HELP chabagan_llm_tokens_total Total reasoning tokens consumed.",
                "# TYPE chabagan_llm_tokens_total counter",
                f"chabagan_llm_tokens_total {self.llm_tokens_total}",
                "# HELP chabagan_platform_slo_availability Platform self-observability SLO.",
                "# TYPE chabagan_platform_slo_availability gauge",
                f"chabagan_platform_slo_availability {slo['availability']}",
            ]
            lines.append("# HELP chabagan_stage_duration_ms_sum Cumulative stage duration ms.")
            lines.append("# TYPE chabagan_stage_duration_ms_sum counter")
            for stage_name, dur in sorted(self.stage_durations_ms.items()):
                safe_name = stage_name.replace('"', '\\"')
                lines.append(f'chabagan_stage_duration_ms_sum{{stage="{safe_name}"}} {dur:.3f}')

            lines.append("# HELP chabagan_self_alert_firing 1 if R13 alert is FIRING else 0.")
            lines.append("# TYPE chabagan_self_alert_firing gauge")
            for alert in self._alerts.values():
                val = 1 if alert.state == "FIRING" else 0
                lines.append(f'chabagan_self_alert_firing{{name="{alert.name}"}} {val}')

        return "\n".join(lines) + "\n"

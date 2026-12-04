"""Hexagonal composition root wiring all 10 mandatory ports purely by config."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text

from app.adapters.changes.multi_source import MultiSourceChangeEventAdapter
from app.adapters.fixtures.adapters import (
    FixtureLogQuery,
    FixtureMetricsQuery,
    FixtureTraceQuery,
)
from app.adapters.fixtures.loader import ScenarioBundle
from app.adapters.reasoning.fault_adapter import FaultReasoningAdapter
from app.adapters.reasoning.gemini_adapter import GeminiReasoningAdapter
from app.adapters.reasoning.rules_adapter import RulesReasoningAdapter
from app.adapters.remediation.git_saga import GitSagaRemediationAdapter, LocalGitSandbox
from app.adapters.storage.audit_store import PostgresAuditStore
from app.adapters.storage.postgres import PostgresDatabase
from app.adapters.storage.privacy_sanitizer import Denied, sanitize_for_purpose
from app.adapters.telemetry.loki_adapter import LokiLogAdapter
from app.adapters.telemetry.prometheus_adapter import PrometheusMetricsAdapter
from app.adapters.telemetry.self_observability import SelfObservabilityRegistry
from app.adapters.telemetry.tempo_adapter import TempoTraceAdapter
from app.core.domain.enums import Role
from app.core.ports.changes import ChangeEventPort
from app.core.ports.reasoning import ReasoningPort
from app.core.ports.remediation import RemediationPort
from app.core.ports.storage import (
    AuditStore,
    Clock,
    CommandResult,
    IncidentCommand,
    NotificationPort,
)
from app.core.ports.telemetry import LogQuery, MetricsQuery, TraceQuery
from app.worker.main import SimulatedClusterRemediationPort

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z0-9_]+):-([^}]*)\}")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        def _repl(match: re.Match[str]) -> str:
            var, default = match.group(1), match.group(2)
            return os.environ.get(var) or default

        return _ENV_PATTERN.sub(_repl, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class AdapterSettings:
    """Resolved adapter selection settings from config/adapters.yaml + overrides."""

    telemetry_mode: str = "fixture"
    prometheus_url: str = "http://localhost:9090"
    loki_url: str = "http://localhost:3100"
    tempo_url: str = "http://localhost:3200"
    otlp_endpoint: str = "http://localhost:4317"
    reasoning_mode: str = "rules"
    gemini_model: str = "gemini-2.5-flash"
    reasoning_timeout_seconds: float = 15.0
    circuit_breaker_failures: int = 3
    circuit_breaker_reset_seconds: float = 60.0
    remediation_mode: str = "sim"
    git_sandbox_url: str = "http://localhost:8090"


def load_adapter_config(
    *,
    profile: str | None = None,
    overrides: dict[str, Any] | None = None,
    config_path: Path | None = None,
) -> AdapterSettings:
    """Load adapter config YAML with optional named profile and dict overrides."""
    path = config_path or Path("config/adapters.yaml")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    expanded = _expand_env(raw or {})

    adapters_cfg = dict(expanded.get("adapters", {}))
    if profile:
        prof = dict(expanded.get("profiles", {}).get(profile, {}))
        for section, values in prof.items():
            if isinstance(values, dict):
                merged = dict(adapters_cfg.get(section, {}))
                merged.update(values)
                adapters_cfg[section] = merged

    if overrides:
        for section, values in overrides.items():
            if isinstance(values, dict):
                merged = dict(adapters_cfg.get(section, {}))
                merged.update(values)
                adapters_cfg[section] = merged

    tel = dict(adapters_cfg.get("telemetry", {}))
    rsn = dict(adapters_cfg.get("reasoning", {}))
    rem = dict(adapters_cfg.get("remediation", {}))

    return AdapterSettings(
        telemetry_mode=str(tel.get("mode", "fixture")),
        prometheus_url=str(tel.get("prometheus_url", "http://localhost:9090")),
        loki_url=str(tel.get("loki_url", "http://localhost:3100")),
        tempo_url=str(tel.get("tempo_url", "http://localhost:3200")),
        otlp_endpoint=str(tel.get("otlp_endpoint", "http://localhost:4317")),
        reasoning_mode=str(rsn.get("mode", "rules")),
        gemini_model=str(rsn.get("gemini_model", "gemini-2.5-flash")),
        reasoning_timeout_seconds=float(rsn.get("timeout_seconds", 15.0)),
        circuit_breaker_failures=int(rsn.get("circuit_breaker_failures", 3)),
        circuit_breaker_reset_seconds=float(rsn.get("circuit_breaker_reset_seconds", 60.0)),
        remediation_mode=str(rem.get("mode", "sim")),
        git_sandbox_url=str(rem.get("git_sandbox_url", "http://localhost:8090")),
    )


class SystemClock:
    """Default Clock port returning current UTC timestamp."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class InAppNotificationAdapter:
    """NotificationPort writing deduplicated, DLP-sanitized records to notifications."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def deliver_sync(
        self,
        event_id: str,
        recipient: str,
        message: str,
        *,
        dispatch_key: str,
    ) -> bool:
        sanitized = sanitize_for_purpose(
            {"summary": message, "incident_id": event_id},
            Role.SRE,
            "chat_notification",
            "in_app_outbox",
        )
        digest = hashlib.sha256(message.encode("utf-8")).hexdigest()
        state = "BLOCKED" if isinstance(sanitized, Denied) else "SENT"
        err = sanitized.reason if isinstance(sanitized, Denied) else None
        with self._db.transaction() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO notifications (
                        id, event_id, kind, recipient_alias, dispatch_key,
                        channel, state, attempts, payload_digest, last_error, time_basis
                    )
                    VALUES (
                        :id, :event_id, 'incident_update', :recipient, :dispatch_key,
                        'in_app', :state, 1, :digest, :err, 'UTC+06:00'
                    )
                    ON CONFLICT (dispatch_key) DO NOTHING
                    """
                ),
                {
                    "id": f"NTF-{uuid.uuid4().hex[:10].upper()}",
                    "event_id": event_id,
                    "recipient": recipient,
                    "dispatch_key": dispatch_key,
                    "state": state,
                    "digest": digest,
                    "err": err,
                },
            )
        return state == "SENT"

    async def deliver(
        self,
        event_id: str,
        recipient: str,
        message: str,
        *,
        dispatch_key: str,
    ) -> bool:
        return await asyncio.to_thread(
            self.deliver_sync, event_id, recipient, message, dispatch_key=dispatch_key
        )


class DefaultIncidentCommand:
    """Driving IncidentCommand port dispatching operational commands."""

    def __init__(self, container: AppContainer) -> None:
        self._container = container

    async def handle(
        self,
        command_name: str,
        payload: dict[str, Any],
        actor: str,
        role: Role,
    ) -> CommandResult:
        return CommandResult(
            status_code=200,
            payload={
                "command": command_name,
                "actor": actor,
                "role": role.value,
                "reasoning_mode": self._container.settings.reasoning_mode,
                "telemetry_mode": self._container.settings.telemetry_mode,
                "remediation_mode": self._container.settings.remediation_mode,
                "payload": payload,
            },
        )


def _empty_bundle() -> ScenarioBundle:
    now = datetime.now(UTC)
    return ScenarioBundle(
        scenario="empty",
        run_id="RUN-EMPTY",
        raw_digest="",
        window_start=now,
        window_end=now,
        requests=(),
        metrics=(),
        logs=(),
        traces=(),
        revisions=(),
        topology={},
        unknown_identifiers=(),
        metadata={},
    )


@dataclass(slots=True)
class AppContainer:
    """Composition root container exposing all 10 mandatory hexagonal ports."""

    settings: AdapterSettings
    db: PostgresDatabase
    observability: SelfObservabilityRegistry
    metrics_query: MetricsQuery
    log_query: LogQuery
    trace_query: TraceQuery
    change_events: ChangeEventPort
    remediation: RemediationPort
    reasoning: ReasoningPort
    notifications: NotificationPort
    audit_store: AuditStore
    clock: Clock
    incident_command: IncidentCommand | None = None


def _build_reasoning_adapter(settings: AdapterSettings) -> ReasoningPort:
    mode = settings.reasoning_mode.lower()
    if mode == "fault":
        return FaultReasoningAdapter()
    if mode == "gemini":
        return GeminiReasoningAdapter(
            model_name=settings.gemini_model,
            timeout_seconds=settings.reasoning_timeout_seconds,
            circuit_breaker_failures=settings.circuit_breaker_failures,
            circuit_breaker_reset_seconds=settings.circuit_breaker_reset_seconds,
            fallback=RulesReasoningAdapter(),
        )
    if mode == "rules":
        return RulesReasoningAdapter()
    raise ValueError(f"Unsupported reasoning adapter mode: {settings.reasoning_mode!r}")


def _build_telemetry_ports(
    settings: AdapterSettings,
    bundle: ScenarioBundle,
) -> tuple[MetricsQuery, LogQuery, TraceQuery]:
    mode = settings.telemetry_mode.lower()
    if mode == "live":
        return (
            PrometheusMetricsAdapter(base_url=settings.prometheus_url),
            LokiLogAdapter(base_url=settings.loki_url),
            TempoTraceAdapter(base_url=settings.tempo_url),
        )
    if mode == "fixture":
        return (
            FixtureMetricsQuery(bundle),
            FixtureLogQuery(bundle),
            FixtureTraceQuery(bundle),
        )
    raise ValueError(f"Unsupported telemetry adapter mode: {settings.telemetry_mode!r}")


def _build_remediation_port(
    settings: AdapterSettings,
    audit_store: PostgresAuditStore,
) -> RemediationPort:
    mode = settings.remediation_mode.lower()
    sandbox = LocalGitSandbox()
    git_saga = GitSagaRemediationAdapter(sandbox, audit_store=audit_store)
    if mode == "git":
        return git_saga
    if mode == "sim":
        return SimulatedClusterRemediationPort(git_saga=git_saga)
    raise ValueError(f"Unsupported remediation adapter mode: {settings.remediation_mode!r}")


def build_container(
    *,
    db: PostgresDatabase | None = None,
    profile: str | None = None,
    overrides: dict[str, Any] | None = None,
    config_path: Path | None = None,
    bundle: ScenarioBundle | None = None,
) -> AppContainer:
    """Wire all 10 mandatory ports purely from config/adapters.yaml + env."""
    settings = load_adapter_config(
        profile=profile,
        overrides=overrides,
        config_path=config_path,
    )
    resolved_db = db or PostgresDatabase(prefer_pooled=True)
    audit_store = PostgresAuditStore(resolved_db)
    observability = SelfObservabilityRegistry(db=resolved_db)
    active_bundle = bundle or _empty_bundle()

    metrics_q, log_q, trace_q = _build_telemetry_ports(settings, active_bundle)
    change_events: ChangeEventPort = MultiSourceChangeEventAdapter(db=resolved_db)
    remediation = _build_remediation_port(settings, audit_store)
    reasoning = _build_reasoning_adapter(settings)
    notifications: NotificationPort = InAppNotificationAdapter(resolved_db)
    clock: Clock = SystemClock()

    container = AppContainer(
        settings=settings,
        db=resolved_db,
        observability=observability,
        metrics_query=metrics_q,
        log_query=log_q,
        trace_query=trace_q,
        change_events=change_events,
        remediation=remediation,
        reasoning=reasoning,
        notifications=notifications,
        audit_store=audit_store,
        clock=clock,
    )
    container.incident_command = DefaultIncidentCommand(container)
    return container

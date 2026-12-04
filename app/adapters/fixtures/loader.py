"""Official fixture loader & schema validator for compact, corrected, and advanced JSONs."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.core.domain.enums import ChangeSource
from app.core.domain.models import (
    ConfigRevision,
    LogLine,
    MetricSample,
    MetricSeries,
    RequestObservation,
    ServiceNode,
    TraceSpan,
    to_utc,
)

BASELINE_SERVICES: frozenset[str] = frozenset(
    {
        "gateway-edge",
        "payments-api",
        "ledger-service",
        "kyc-service",
        "fx-rates-service",
        "fx-rates-cache",
        "settlement-service",
        "notification-service",
    }
)


@dataclass(frozen=True, slots=True)
class ScenarioBundle:
    """Normalized fixture bundle ready for Observe, Correlate, Attribute, and Replay."""

    scenario: str
    run_id: str
    raw_digest: str
    window_start: datetime
    window_end: datetime
    requests: tuple[RequestObservation, ...]
    metrics: tuple[MetricSeries, ...]
    logs: tuple[LogLine, ...]
    traces: tuple[TraceSpan, ...]
    revisions: tuple[ConfigRevision, ...]
    topology: dict[str, ServiceNode]
    unknown_identifiers: tuple[str, ...]
    metadata: dict[str, Any]


def _parse_timestamp(value: Any, window_start: datetime) -> datetime:
    if isinstance(value, (int, float)):
        return (window_start + timedelta(seconds=float(value))).astimezone(UTC)
    if isinstance(value, str):
        return to_utc(value)
    raise ValueError(f"Unsupported timestamp value in fixture: {value!r}")


def _parse_change_source(raw_source: str | None) -> ChangeSource:
    mapping = {
        "git": ChangeSource.GIT,
        "gitops": ChangeSource.GITOPS,
        "k8s_audit": ChangeSource.K8S_AUDIT,
        "k8s-audit": ChangeSource.K8S_AUDIT,
        "feature_flag": ChangeSource.FEATURE_FLAG,
        "feature-flag": ChangeSource.FEATURE_FLAG,
    }
    if raw_source is None:
        return ChangeSource.GIT
    return mapping.get(raw_source.lower(), ChangeSource.GIT)


def _flatten_strings(items: Any) -> set[str]:
    result: set[str] = set()
    if isinstance(items, str):
        result.add(items)
    elif isinstance(items, list):
        for item in items:
            result.update(_flatten_strings(item))
    return result


def _build_topology(context: dict[str, Any]) -> dict[str, ServiceNode]:
    raw_services = context.get("services", [])
    edge_path = _flatten_strings(context.get("edge_path", []))
    topology: dict[str, ServiceNode] = {}
    if isinstance(raw_services, list):
        for svc in raw_services:
            if isinstance(svc, str):
                topology[svc] = ServiceNode(
                    id=svc,
                    name=svc,
                    owning_team="unknown",
                    on_edge_path=(svc in edge_path),
                )
            elif isinstance(svc, dict) and "id" in svc:
                sid = str(svc["id"])
                topology[sid] = ServiceNode(
                    id=sid,
                    name=str(svc.get("name", sid)),
                    owning_team=str(svc.get("owner", svc.get("owning_team", "unknown"))),
                    on_edge_path=bool(
                        svc.get("edge_path", svc.get("on_edge_path", sid in edge_path))
                    ),
                    dependencies=tuple(str(d) for d in svc.get("dependencies", ())),
                    control_plane_objects=tuple(
                        str(o) for o in svc.get("control_plane_objects", ())
                    ),
                )
    return topology


def load_scenario_bundle(
    scenario_path: Path,
    run_id: str,
    *,
    known_services: frozenset[str] | None = None,
) -> ScenarioBundle:
    """Load and validate a compact, corrected, or advanced fixture JSON without coercion."""
    raw_bytes = scenario_path.read_bytes()
    raw_digest = hashlib.sha256(raw_bytes).hexdigest()
    data: dict[str, Any] = json.loads(raw_bytes.decode("utf-8"))

    window = data.get("window", {})
    window_start = to_utc(window.get("start", "2026-12-03T02:00:00+06:00"))
    window_end = to_utc(window.get("end", "2026-12-03T02:05:00+06:00"))

    context = data.get("context", {})
    topology = _build_topology(context if isinstance(context, dict) else {})
    allowed_services = (
        known_services
        if known_services is not None
        else (frozenset(topology.keys()) if topology else BASELINE_SERVICES)
    )
    unknown_ids: set[str] = set()

    # 1. Columnar request_observations
    requests: list[RequestObservation] = []
    req_block = data.get("request_observations", {})
    if isinstance(req_block, dict) and "columns" in req_block and "rows" in req_block:
        cols: list[str] = list(req_block["columns"])
        col_idx = {name: i for i, name in enumerate(cols)}
        for idx, row in enumerate(req_block["rows"], start=1):
            req_id = f"{run_id}:REQ-{idx:05d}"
            ts = _parse_timestamp(row[col_idx["timestamp"]], window_start)
            route = str(row[col_idx["route"]])
            service = str(row[col_idx["service"]])
            if service not in allowed_services:
                unknown_ids.add(service)
            outcome = str(row[col_idx["outcome"]])
            attempt = int(row[col_idx["attempt_number"]]) if "attempt_number" in col_idx else 1
            is_canary = bool(row[col_idx["is_canary"]]) if "is_canary" in col_idx else False
            mesh_rej = bool(row[col_idx["mesh_rejected"]]) if "mesh_rejected" in col_idx else False
            latency = float(row[col_idx["latency_ms"]]) if "latency_ms" in col_idx else 0.0
            status_code = (
                int(row[col_idx["status_code"]])
                if "status_code" in col_idx
                else (200 if outcome == "success" else (429 if mesh_rej else 503))
            )
            merchant_id = (
                str(row[col_idx["merchant_id"]])
                if "merchant_id" in col_idx and row[col_idx["merchant_id"]] is not None
                else None
            )
            requests.append(
                RequestObservation(
                    observation_id=req_id,
                    run_id=run_id,
                    request_id=req_id,
                    timestamp=ts,
                    route=route,
                    service=service,
                    status_code=status_code,
                    outcome=outcome,
                    attempt_number=attempt,
                    is_canary=is_canary,
                    mesh_rejected=mesh_rej,
                    is_retry_attempt=(attempt > 1),
                    latency_ms=latency,
                    merchant_id=merchant_id,
                )
            )

    # 2. Metric series (baseline + advanced counters)
    metrics: list[MetricSeries] = []
    for item in data.get("metric_series", []):
        raw_labels = {str(k): str(v) for k, v in item.get("labels", {}).items()}
        svc = raw_labels.get("service", "unknown")
        ts = _parse_timestamp(item.get("window_end", window_end.isoformat()), window_start)
        metrics.append(
            MetricSeries(
                metric_name=str(item.get("name", "unknown")),
                service=svc,
                labels=dict(raw_labels),
                raw_labels=raw_labels,
                samples=(MetricSample(timestamp=ts, value=float(item.get("value", 0.0))),),
            )
        )

    # 3. Log lines (baseline + advanced otlp.logs)
    logs: list[LogLine] = []
    raw_logs = list(data.get("log_lines", []))
    otlp = data.get("otlp", {})
    if isinstance(otlp, dict):
        raw_logs.extend(otlp.get("logs", []))
    for item in raw_logs:
        if not isinstance(item, dict):
            continue
        svc = str(item.get("service", "unknown"))
        if svc != "unknown" and svc not in allowed_services:
            unknown_ids.add(svc)
        ts = _parse_timestamp(item.get("timestamp", window_start.isoformat()), window_start)
        raw_attrs = {str(k): str(v) for k, v in item.items() if k not in {"message", "timestamp"}}
        logs.append(
            LogLine(
                timestamp=ts,
                service=svc,
                level=str(item.get("level", "info")).upper(),
                message=str(item.get("message", "")),
                trace_id=item.get("trace_id"),
                request_id=item.get("request_id"),
                attributes=dict(raw_attrs),
                raw_attributes=raw_attrs,
            )
        )

    # 4. Trace spans (baseline + advanced otlp.traces)
    traces: list[TraceSpan] = []
    raw_spans = list(data.get("trace_spans", []))
    if isinstance(otlp, dict):
        raw_spans.extend(otlp.get("traces", []))
    for item in raw_spans:
        if not isinstance(item, dict):
            continue
        svc = str(item.get("service", "unknown"))
        if svc != "unknown" and svc not in allowed_services:
            unknown_ids.add(svc)
        raw_attrs = {str(k): str(v) for k, v in item.get("attributes", {}).items()}
        status_str = raw_attrs.get("http.response.status_code") or raw_attrs.get("http.status_code")
        http_status = int(status_str) if status_str and status_str.isdigit() else None
        traces.append(
            TraceSpan(
                trace_id=str(item.get("trace_id", "")),
                span_id=str(item.get("span_id", item.get("id", ""))),
                parent_span_id=item.get("parent_span_id"),
                service=svc,
                operation=str(raw_attrs.get("http.route", item.get("name", "unknown"))),
                kind=str(item.get("span_kind", item.get("kind", "SERVER"))),
                status_code=str(item.get("status_code", "UNSET")),
                http_status=http_status,
                start_time=_parse_timestamp(
                    item.get("timestamp", window_start.isoformat()), window_start
                ),
                duration_ms=float(item.get("duration_ms", 0.0)),
                request_id=raw_attrs.get("x-request-id"),
                attributes=dict(raw_attrs),
                raw_attributes=raw_attrs,
            )
        )

    # 5. Config revisions / 4-source change_events
    revisions: list[ConfigRevision] = []
    raw_revs = list(data.get("config_revisions", [])) + list(data.get("change_events", []))
    for idx, item in enumerate(raw_revs, start=1):
        if not isinstance(item, dict):
            continue
        committed_raw = item.get("committed_at") or item.get("at") or window_start.isoformat()
        sync_raw = item.get("effective_sync_at") or item.get("synced_at")
        revisions.append(
            ConfigRevision(
                revision_id=str(item.get("id") or item.get("sha") or f"REV-{idx:03d}"),
                source=_parse_change_source(item.get("source")),
                object_kind=str(item.get("object_kind", "Config")),
                object_name=str(item.get("object_name") or item.get("path") or "unknown"),
                field_path=str(item.get("field") or item.get("field_path") or ""),
                previous_value=str(item.get("previous_value") or item.get("previous") or ""),
                current_value=str(item.get("current_value") or item.get("current") or ""),
                author=str(item.get("author", "unknown")),
                merger=item.get("merged_by") or item.get("merger"),
                service_account=item.get("service_account"),
                committed_at=to_utc(committed_raw),
                effective_sync_at=to_utc(sync_raw) if sync_raw else None,
                is_emergency=bool(item.get("is_emergency", False)),
                emergency_id=item.get("emergency_id"),
                self_heal_managed=bool(item.get("self_heal_managed", False)),
            )
        )

    metadata = {
        "title": data.get("title"),
        "reading": data.get("reading"),
        "corrections": data.get("corrections"),
        "notes": data.get("notes"),
    }

    return ScenarioBundle(
        scenario=str(data.get("scenario", scenario_path.stem)),
        run_id=run_id,
        raw_digest=raw_digest,
        window_start=window_start,
        window_end=window_end,
        requests=tuple(requests),
        metrics=tuple(metrics),
        logs=tuple(logs),
        traces=tuple(traces),
        revisions=tuple(revisions),
        topology=topology,
        unknown_identifiers=tuple(sorted(unknown_ids)),
        metadata=metadata,
    )

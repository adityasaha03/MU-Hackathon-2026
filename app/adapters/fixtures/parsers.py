"""Fixture parsing helpers for logs, trace spans, and config revisions."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.core.domain.enums import ChangeSource
from app.core.domain.models import ConfigRevision, LogLine, TraceSpan, to_utc


def parse_timestamp(raw: Any, default: datetime) -> datetime:
    """Parse ISO-8601 timestamp or Unix-nano string with fallback to default."""
    if isinstance(raw, str) and raw:
        if raw.isdigit():
            return datetime.fromtimestamp(int(raw) / 1_000_000_000, tz=UTC)
        try:
            return to_utc(raw)
        except ValueError:
            return default
    if isinstance(raw, (int, float)) and raw > 1_000_000_000_000:
        return datetime.fromtimestamp(float(raw) / 1_000_000_000, tz=UTC)
    return default


def _otlp_attrs_to_dict(raw_attrs: Any) -> dict[str, str]:
    """Convert OTLP key/value attribute list or flat dict into string dict."""
    if isinstance(raw_attrs, dict):
        return {str(k): str(v) for k, v in raw_attrs.items()}
    result: dict[str, str] = {}
    if isinstance(raw_attrs, list):
        for entry in raw_attrs:
            if not isinstance(entry, dict) or "key" not in entry:
                continue
            val = entry.get("value", {})
            if isinstance(val, dict):
                extracted = (
                    val.get("stringValue")
                    if "stringValue" in val
                    else val.get("intValue")
                    if "intValue" in val
                    else val.get("doubleValue")
                    if "doubleValue" in val
                    else val.get("boolValue")
                    if "boolValue" in val
                    else val
                )
            else:
                extracted = val
            result[str(entry["key"])] = str(extracted)
    return result


def parse_change_source(raw: Any) -> ChangeSource:
    """Normalize change source strings to ChangeSource enum."""
    val = str(raw or "git").lower()
    if val in {"git", "git_commit"}:
        return ChangeSource.GIT
    if val in {"gitops", "argocd", "flux"}:
        return ChangeSource.GITOPS
    if val in {"k8s", "k8s_audit", "kubernetes"}:
        return ChangeSource.K8S_AUDIT
    if val in {"feature_flag", "flag", "flags"}:
        return ChangeSource.FEATURE_FLAG
    return ChangeSource.GIT


def parse_logs(
    data: dict[str, Any],
    window_start: datetime,
    allowed_services: frozenset[str],
    unknown_ids: set[str],
) -> list[LogLine]:
    """Parse baseline log_lines and advanced otlp.logs (flat or resourceLogs) into LogLine."""
    logs: list[LogLine] = []
    raw_logs = list(data.get("log_lines", []))
    otlp = data.get("otlp", {})
    if isinstance(otlp, dict):
        otlp_logs = otlp.get("logs", [])
        if isinstance(otlp_logs, list):
            raw_logs.extend(otlp_logs)
        elif isinstance(otlp_logs, dict):
            for res_log in otlp_logs.get("resourceLogs", []):
                if not isinstance(res_log, dict):
                    continue
                res_attrs = _otlp_attrs_to_dict(
                    res_log.get("resource", {}).get("attributes", [])
                )
                res_svc = res_attrs.get("service.name", "unknown")
                for scope_log in res_log.get("scopeLogs", []):
                    for rec in scope_log.get("logRecords", []):
                        if not isinstance(rec, dict):
                            continue
                        rec_attrs = _otlp_attrs_to_dict(rec.get("attributes", []))
                        svc = rec_attrs.get("service.name", res_svc)
                        body = rec.get("body", {})
                        msg = (
                            str(body.get("stringValue", ""))
                            if isinstance(body, dict)
                            else str(body)
                        )
                        raw_logs.append(
                            {
                                "service": svc,
                                "timestamp": rec.get("timeUnixNano") or window_start.isoformat(),
                                "level": rec.get("severityText", "INFO"),
                                "message": msg,
                                "trace_id": rec.get("traceId") or rec_attrs.get("trace_id"),
                                "request_id": rec_attrs.get("x-request-id"),
                                **rec_attrs,
                            }
                        )
    for item in raw_logs:
        if not isinstance(item, dict):
            continue
        svc = str(item.get("service", "unknown"))
        if svc != "unknown" and svc not in allowed_services:
            unknown_ids.add(svc)
        ts = parse_timestamp(item.get("timestamp", window_start.isoformat()), window_start)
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
    return logs


def parse_traces(
    data: dict[str, Any],
    window_start: datetime,
    allowed_services: frozenset[str],
    unknown_ids: set[str],
) -> list[TraceSpan]:
    """Parse baseline trace_spans and advanced otlp.traces (flat or resourceSpans)."""
    traces: list[TraceSpan] = []
    otlp = data.get("otlp", {})
    raw_spans = list(data.get("trace_spans", []))
    if isinstance(otlp, dict):
        otlp_traces = otlp.get("traces", [])
        if isinstance(otlp_traces, list):
            raw_spans.extend(otlp_traces)
        elif isinstance(otlp_traces, dict):
            for res_span in otlp_traces.get("resourceSpans", []):
                if not isinstance(res_span, dict):
                    continue
                res_attrs = _otlp_attrs_to_dict(
                    res_span.get("resource", {}).get("attributes", [])
                )
                res_svc = res_attrs.get("service.name", "unknown")
                for scope_span in res_span.get("scopeSpans", []):
                    for sp in scope_span.get("spans", []):
                        if not isinstance(sp, dict):
                            continue
                        sp_attrs = _otlp_attrs_to_dict(sp.get("attributes", []))
                        svc = sp_attrs.get("service.name", res_svc)
                        start_raw = sp.get("startTimeUnixNano")
                        end_raw = sp.get("endTimeUnixNano")
                        duration_ms = 0.0
                        if (
                            isinstance(start_raw, (int, str))
                            and isinstance(end_raw, (int, str))
                            and str(start_raw).isdigit()
                            and str(end_raw).isdigit()
                        ):
                            duration_ms = max(0.0, (int(end_raw) - int(start_raw)) / 1_000_000.0)
                        status_obj = sp.get("status", {})
                        status_code = (
                            str(status_obj.get("code", "UNSET"))
                            if isinstance(status_obj, dict)
                            else str(status_obj or "UNSET")
                        )
                        raw_spans.append(
                            {
                                "trace_id": sp.get("traceId", ""),
                                "span_id": sp.get("spanId", ""),
                                "parent_span_id": sp.get("parentSpanId"),
                                "service": svc,
                                "name": sp.get("name", "unknown"),
                                "span_kind": sp.get("kind", "SERVER"),
                                "status_code": status_code,
                                "timestamp": start_raw or window_start.isoformat(),
                                "duration_ms": duration_ms,
                                "attributes": sp_attrs,
                            }
                        )
    for item in raw_spans:
        if not isinstance(item, dict):
            continue
        svc = str(item.get("service", "unknown"))
        if svc != "unknown" and svc not in allowed_services:
            unknown_ids.add(svc)
        raw_attrs = _otlp_attrs_to_dict(item.get("attributes", {}))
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
                start_time=parse_timestamp(
                    item.get("timestamp", window_start.isoformat()), window_start
                ),
                duration_ms=float(item.get("duration_ms", 0.0)),
                request_id=raw_attrs.get("x-request-id"),
                attributes=dict(raw_attrs),
                raw_attributes=raw_attrs,
            )
        )
    return traces


def parse_revisions(data: dict[str, Any], window_start: datetime) -> list[ConfigRevision]:
    """Parse config_revisions and 4-source change_events into ConfigRevision objects."""
    revisions: list[ConfigRevision] = []
    raw_revs = list(data.get("config_revisions", [])) + list(data.get("change_events", []))
    for idx, item in enumerate(raw_revs, start=1):
        if not isinstance(item, dict):
            continue
        source = parse_change_source(item.get("source"))
        committed_raw = item.get("committed_at") or item.get("at") or window_start.isoformat()
        sync_raw = item.get("effective_sync_at") or item.get("synced_at")
        path = str(item.get("path") or "")
        stem = path.rsplit("/", 1)[-1].removesuffix(".yaml").removesuffix(".yml") if path else None
        inferred_name = (
            item.get("object_name")
            or stem
            or item.get("resource")
            or item.get("flag")
            or item.get("app")
            or "unknown"
        )
        inferred_kind = str(
            item.get("object_kind")
            or (
                "DestinationRule"
                if "destinationrules/" in path
                else "Deployment"
                if "deployments/" in path
                else "FeatureFlag"
                if source == ChangeSource.FEATURE_FLAG
                else "ConfigMap"
                if source == ChangeSource.K8S_AUDIT
                else "Application"
                if source == ChangeSource.GITOPS
                else "Config"
            )
        )
        inferred_field = str(
            item.get("field")
            or item.get("field_path")
            or item.get("flag")
            or item.get("verb")
            or item.get("event")
            or ""
        )
        inferred_author = str(
            item.get("author")
            or item.get("user")
            or item.get("actor")
            or item.get("initiated_by")
            or "unknown"
        )
        revisions.append(
            ConfigRevision(
                revision_id=str(
                    item.get("id")
                    or item.get("sha")
                    or item.get("revision")
                    or f"REV-{idx:03d}"
                ),
                source=source,
                object_kind=inferred_kind,
                object_name=str(inferred_name),
                field_path=inferred_field,
                previous_value=str(item.get("previous_value") or item.get("previous") or ""),
                current_value=str(
                    item.get("current_value")
                    or item.get("current")
                    or item.get("result")
                    or item.get("note")
                    or ""
                ),
                author=inferred_author,
                merger=item.get("merged_by") or item.get("merger"),
                service_account=item.get("service_account"),
                committed_at=to_utc(committed_raw),
                effective_sync_at=to_utc(sync_raw) if sync_raw else None,
                is_emergency=bool(item.get("is_emergency", False)),
                emergency_id=item.get("emergency_id"),
                self_heal_managed=bool(item.get("self_heal_managed", False)),
            )
        )
    return revisions

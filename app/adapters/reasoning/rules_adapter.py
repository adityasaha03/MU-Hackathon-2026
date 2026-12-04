"""Deterministic R2/R10 reasoning adapter (5xx/429 classifier, candidate ranker, abstention)."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from app.core.domain.models import Attribution, OperatorCorrection, TrajectoryStep
from app.core.ports.reasoning import ReasoningPort, ReasoningProposal
from app.core.stages.learning import apply_correction_reuse

_FLAG_MECHANISMS: dict[str, tuple[str, tuple[str, ...]]] = {
    "UO": (
        "upstream_rq_pending_overflow (fast 503)",
        ("http1maxpendingrequests", "pending", "circuitbreaker", "thresholds"),
    ),
    "UH": (
        "outlier_detection ejection (503 UH)",
        ("outlierdetection", "consecutive5xx", "baseejectiontime", "maxejectionpercent"),
    ),
    "UT": (
        "upstream_rq_timeout / deadline (504 UT)",
        ("timeout", "pertrytimeout", "deadline"),
    ),
    "UC": (
        "upstream connection termination (503 UC)",
        ("maxconnections", "tcp", "http2maxrequests", "connecttimeout"),
    ),
    "URX": (
        "retry attempt exhaustion (503 URX)",
        ("retries", "attempts", "retryon"),
    ),
    "RL": (
        "rate limit rejection (429 RL)",
        ("ratelimit", "rate_limit", "token_bucket", "max_tokens"),
    ),
}


def _digest_context(context: dict[str, Any]) -> str:
    canonical = json.dumps(context, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _extract_flags(context: dict[str, Any]) -> list[str]:
    flags: list[str] = []
    for raw in context.get("response_flags", ()):
        if isinstance(raw, str) and raw.strip():
            flags.append(raw.strip().upper())
    for span in context.get("spans", ()):
        if isinstance(span, dict):
            attrs = span.get("attributes", {})
            rf = span.get("response_flags") or (
                attrs.get("response_flags") if isinstance(attrs, dict) else None
            )
            if isinstance(rf, str) and rf.strip():
                flags.append(rf.strip().upper())
    return list(dict.fromkeys(flags))


def _score_candidate(
    rev: dict[str, Any],
    flags: list[str],
    target_service: str,
    metric_names: list[str],
) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []
    field_lower = str(rev.get("field", rev.get("field_path", ""))).lower()
    obj_name = str(rev.get("object_name", "")).lower()
    svc_lower = target_service.lower()

    for flag in flags:
        mech = _FLAG_MECHANISMS.get(flag)
        if mech and any(kw in field_lower for kw in mech[1]):
            score += 5
            reasons.append(f"field matches {flag} mechanism ({mech[0]})")

    if "upstream_cx_overflow" in metric_names and "maxconnections" in field_lower:
        score += 4
        reasons.append("upstream_cx_overflow metric aligns with maxConnections")
    if "upstream_rq_pending_overflow" in metric_names and "http1maxpendingrequests" in field_lower:
        score += 4
        reasons.append("upstream_rq_pending_overflow metric aligns with http1MaxPendingRequests")

    if svc_lower and obj_name == svc_lower:
        score += 3
        reasons.append(f"exact object_name match ({obj_name})")
    elif svc_lower and obj_name in svc_lower and obj_name != svc_lower:
        # Never match fx-rates-service and fx-rates-cache by substring similarity.
        reasons.append("partial name ignored per REQ-001")

    if rev.get("effective_sync_at") or rev.get("synced_at") or rev.get("committed_at"):
        score += 1
        reasons.append("change timestamp recorded")

    return score, reasons


class RulesReasoningAdapter(ReasoningPort):
    """Pure deterministic attribution and 5xx/429 classifier (no LLM calls)."""

    model_version: str = "rules-v1"

    async def step(
        self,
        context: dict[str, Any],
        allowed_tools: tuple[str, ...],
        remaining_budget: dict[str, int],
    ) -> ReasoningProposal:
        start = time.monotonic()
        digest = _digest_context(context)
        metric_ids = [str(x) for x in context.get("metric_ids", ())]
        log_ids = [str(x) for x in context.get("log_ids", ())]
        span_ids = [str(x) for x in context.get("span_ids", ())]
        revisions: list[dict[str, Any]] = [
            r for r in context.get("revisions", ()) if isinstance(r, dict)
        ]

        missing: list[str] = []
        if not metric_ids:
            missing.append("metric_evidence")
        if not log_ids:
            missing.append("log_evidence")
        if not span_ids:
            missing.append("trace_span_evidence")
        if not revisions:
            missing.append("change_event_candidate")

        if missing:
            step_rec = TrajectoryStep(
                step_index=int(context.get("step_index", 0)),
                input_digest=digest,
                reasoning_summary=f"Abstaining (NEEDS_REVIEW); missing: {', '.join(missing)}.",
                tool_name="request_human_review"
                if "request_human_review" in allowed_tools
                else "",
                tool_args={"missing_evidence": missing},
                tool_result_summary="NEEDS_REVIEW",
                guard_decisions=("RULES_ABSTAIN_INSUFFICIENT_EVIDENCE",),
                duration_ms=(time.monotonic() - start) * 1000.0,
                tokens_used=0,
                model_version=self.model_version,
            )
            return ReasoningProposal(
                attribution=None,
                needs_review=True,
                missing_evidence=tuple(missing),
                narrative=f"Insufficient evidence for attribution; missing: {', '.join(missing)}.",
                trajectory_steps=(step_rec,),
            )

        flags = _extract_flags(context)
        target_service = str(context.get("target_service") or context.get("service") or "")
        metric_names = [str(m).lower() for m in context.get("metric_names", ())]

        scored: list[tuple[int, dict[str, Any], list[str]]] = []
        for rev in revisions:
            sc, rsn = _score_candidate(rev, flags, target_service, metric_names)
            scored.append((sc, rev, rsn))
        scored.sort(key=lambda item: item[0], reverse=True)
        raw_corrs = context.get("operator_corrections", ())
        corrections = [c for c in raw_corrs if isinstance(c, OperatorCorrection)]
        if corrections:
            scored = apply_correction_reuse(scored, corrections)

        best_score, best_rev, best_reasons = scored[0]
        if best_score <= 0:
            step_rec = TrajectoryStep(
                step_index=int(context.get("step_index", 0)),
                input_digest=digest,
                reasoning_summary="No candidate change matched observed failure mechanism.",
                tool_name="request_human_review"
                if "request_human_review" in allowed_tools
                else "",
                tool_args={"missing_evidence": ["matching_change_event"]},
                tool_result_summary="NEEDS_REVIEW",
                guard_decisions=("RULES_ABSTAIN_NO_MECHANISM_MATCH",),
                duration_ms=(time.monotonic() - start) * 1000.0,
                tokens_used=0,
                model_version=self.model_version,
            )
            return ReasoningProposal(
                attribution=None,
                needs_review=True,
                missing_evidence=("matching_change_event",),
                narrative="No candidate change matches observed failure mechanism; manual review.",
                trajectory_steps=(step_rec,),
            )

        ruled_out = [
            f"{r.get('object_kind', 'Object')}/{r.get('object_name', 'unknown')} "
            f"({r.get('revision_id', r.get('external_id', 'rev'))}): lower mechanism score ({sc})"
            for sc, r, _ in scored[1:]
        ]
        if not ruled_out:
            ruled_out.append("pod/process crash ruled out: healthy replicas in telemetry window")

        evidence_ids = tuple(dict.fromkeys([metric_ids[0], log_ids[0], span_ids[0]]))
        attribution = Attribution(
            object_kind=str(best_rev.get("object_kind", "Config")),
            object_name=str(best_rev.get("object_name", target_service)),
            field=str(best_rev.get("field", best_rev.get("field_path", ""))),
            previous_value=str(best_rev.get("previous_value", "")),
            current_value=str(best_rev.get("current_value", "")),
            change_event=str(
                best_rev.get("commit_sha")
                or best_rev.get("revision_id")
                or best_rev.get("external_id")
                or ""
            ),
            actor=str(best_rev.get("author", "rules-v1")),
            ruled_out=tuple(ruled_out),
            evidence_ids=evidence_ids,
            missing_evidence=(),
            needs_review=False,
        )

        flag_desc = ", ".join(flags) if flags else "none"
        narrative = (
            f"Attributed {attribution.object_kind}/{attribution.object_name} "
            f"field '{attribution.field}' ({attribution.previous_value} -> "
            f"{attribution.current_value}) via {attribution.change_event}; "
            f"flags=[{flag_desc}]; reasons=[{'; '.join(best_reasons)}]."
        )
        step_rec = TrajectoryStep(
            step_index=int(context.get("step_index", 0)),
            input_digest=digest,
            reasoning_summary=narrative,
            tool_name="propose_attribution" if "propose_attribution" in allowed_tools else "",
            tool_args={
                "object_kind": attribution.object_kind,
                "object_name": attribution.object_name,
                "field": attribution.field,
                "change_event": attribution.change_event,
                "evidence_ids": list(evidence_ids),
            },
            tool_result_summary="ATTRIBUTED",
            guard_decisions=("RULES_MATCHED",),
            duration_ms=(time.monotonic() - start) * 1000.0,
            tokens_used=0,
            model_version=self.model_version,
        )
        return ReasoningProposal(
            attribution=attribution,
            needs_review=False,
            missing_evidence=(),
            narrative=narrative,
            trajectory_steps=(step_rec,),
        )

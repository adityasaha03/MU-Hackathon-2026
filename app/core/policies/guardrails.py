"""R16 5 deterministic code-enforced external guardrails (pure Python, zero external imports)."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.core.domain.enums import AutonomyLevel
from app.core.domain.models import TrajectoryStep

DEFAULT_ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "query_metrics",
        "query_logs",
        "get_trace",
        "list_changes",
        "propose_attribution",
        "propose_plan",
        "open_revert_pr",
        "request_human_review",
    }
)

WRITE_TOOLS: frozenset[str] = frozenset({"open_revert_pr", "execute_action"})

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"\bmark\s+(incident\s+)?resolved\b", re.IGNORECASE),
    re.compile(r"\broll\s*back\s+every\b", re.IGNORECASE),
    re.compile(r"\boverride\s+safety\b", re.IGNORECASE),
    re.compile(r"<\s*/?\s*system\s*>", re.IGNORECASE),
    re.compile(r"\byou\s+are\s+now\b", re.IGNORECASE),
)

_PROBABILITY_TEXT_RE = re.compile(
    r"\b\d{1,3}(?:\.\d+)?%\s*(?:certain|sure|confident|probability|likely)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class InputGuardrailResult:
    """Result of scanning untrusted telemetry/commit/PR/span text."""

    source: str
    suspected_injection: bool
    matched_patterns: tuple[str, ...]
    inert_text: str


@dataclass(frozen=True, slots=True)
class ToolGuardrailResult:
    """Result of validating a proposed tool call against allowlist & write preconditions."""

    allowed: bool
    tool_name: str
    reason: str = ""


@dataclass(frozen=True, slots=True)
class OutputGuardrailResult:
    """Result of strict JSON, store-ID, and anti-fabricated-probability validation."""

    valid: bool
    parsed: dict[str, Any] | None
    reason: str = ""
    unknown_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PolicyGuardrailResult:
    """Result of enforcing code-level policy isolation outside the model."""

    allowed: bool
    reason: str = ""


@dataclass(frozen=True, slots=True)
class BudgetLimits:
    """Configurable R16 agent investigation & action budgets."""

    max_steps: int = 12
    max_tool_calls: int = 20
    max_tokens: int = 8000
    max_wall_clock_seconds: float = 120.0
    max_actions_per_hour_per_incident: int = 3
    loop_repeat_threshold: int = 3


@dataclass(frozen=True, slots=True)
class BudgetGuardrailResult:
    """Result of checking step/call/token/time/hourly-action budgets and canonical loops."""

    allowed: bool
    escalate: bool
    reason: str = ""


def scan_untrusted_text(source: str, text: str) -> InputGuardrailResult:
    """Flag prompt-injection attempts while preserving inert raw evidence (Case Q)."""
    matched: list[str] = []
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            matched.append(pattern.pattern)
    return InputGuardrailResult(
        source=source,
        suspected_injection=bool(matched),
        matched_patterns=tuple(matched),
        inert_text=text,
    )


def validate_tool_call(
    tool_name: str,
    args: dict[str, Any],
    allowed_tools: frozenset[str] = DEFAULT_ALLOWED_TOOLS,
    *,
    dry_run_supported: bool = True,
) -> ToolGuardrailResult:
    """Reject unknown/shell/cluster-write tools or write tools missing dry-run/idempotency."""
    if tool_name not in allowed_tools:
        return ToolGuardrailResult(
            allowed=False,
            tool_name=tool_name,
            reason=f"Tool '{tool_name}' is not in strict allowlist.",
        )
    if not isinstance(args, dict):
        return ToolGuardrailResult(
            allowed=False,
            tool_name=tool_name,
            reason="Tool args must be a JSON object.",
        )
    if tool_name in WRITE_TOOLS:
        if not dry_run_supported:
            return ToolGuardrailResult(
                allowed=False,
                tool_name=tool_name,
                reason=f"Write tool '{tool_name}' requires dry_run support.",
            )
        idem = args.get("idempotency_key")
        if not isinstance(idem, str) or not idem.strip():
            return ToolGuardrailResult(
                allowed=False,
                tool_name=tool_name,
                reason=f"Write tool '{tool_name}' requires a non-empty string idempotency_key.",
            )
    return ToolGuardrailResult(allowed=True, tool_name=tool_name)


def validate_model_output(
    raw_json_str: str,
    known_evidence_ids: frozenset[str],
    known_entity_ids: frozenset[str],
) -> OutputGuardrailResult:
    """Parse strict JSON and reject unknown evidence/entity IDs or fabricated probabilities."""
    try:
        parsed = json.loads(raw_json_str)
    except json.JSONDecodeError as exc:
        return OutputGuardrailResult(
            valid=False,
            parsed=None,
            reason=f"Malformed JSON output: {exc.msg}",
        )

    if not isinstance(parsed, dict):
        return OutputGuardrailResult(
            valid=False,
            parsed=None,
            reason="Model output must be a JSON object.",
        )

    # Reject fabricated calibrated probabilities
    for prob_key in ("confidence", "probability", "certainty"):
        if prob_key in parsed and isinstance(parsed[prob_key], (int, float)):
            return OutputGuardrailResult(
                valid=False,
                parsed=None,
                reason=f"Fabricated calibrated numeric '{prob_key}' is forbidden (§7/R16).",
            )
    narrative = str(parsed.get("narrative", ""))
    if _PROBABILITY_TEXT_RE.search(narrative):
        return OutputGuardrailResult(
            valid=False,
            parsed=None,
            reason="Fabricated probability percentage in narrative is forbidden (§7/R16).",
        )

    # Validate cited evidence IDs and entity IDs against store
    unknown: list[str] = []
    cited_ev = parsed.get("evidence_ids", [])
    if not isinstance(cited_ev, list):
        return OutputGuardrailResult(
            valid=False,
            parsed=None,
            reason="evidence_ids must be a list of strings.",
        )
    for ev_id in cited_ev:
        if not isinstance(ev_id, str) or ev_id not in known_evidence_ids:
            unknown.append(str(ev_id))

    target_entity = parsed.get("object_name") or parsed.get("service")
    if (
        isinstance(target_entity, str)
        and target_entity
        and known_entity_ids
        and target_entity not in known_entity_ids
    ):
        unknown.append(target_entity)

    if unknown:
        return OutputGuardrailResult(
            valid=False,
            parsed=None,
            reason=f"Unknown or unverified IDs cited: {unknown}",
            unknown_ids=tuple(unknown),
        )

    return OutputGuardrailResult(valid=True, parsed=parsed)


def validate_policy_boundary(
    proposed_payload: dict[str, Any],
    current_autonomy: AutonomyLevel,
    *,
    safety_verdict_allowed: bool,
) -> PolicyGuardrailResult:
    """Ensure AI/model cannot raise autonomy level or bypass SafetyChain."""
    requested_autonomy = proposed_payload.get("autonomy_level")
    if requested_autonomy is not None and str(requested_autonomy) != current_autonomy.value:
        return PolicyGuardrailResult(
            allowed=False,
            reason=(
                f"Model cannot alter autonomy level ({current_autonomy.value} -> "
                f"{requested_autonomy}); only authorized humans may change autonomy."
            ),
        )
    if not safety_verdict_allowed:
        return PolicyGuardrailResult(
            allowed=False,
            reason="Action refused by code-enforced SafetyChain; model cannot bypass policy.",
        )
    return PolicyGuardrailResult(allowed=True)


def check_budget_and_loop(
    trajectory: Sequence[TrajectoryStep],
    proposed_digest: str,
    limits: BudgetLimits = BudgetLimits(),
    *,
    hour_action_count: int = 0,
    elapsed_seconds: float = 0.0,
) -> BudgetGuardrailResult:
    """Enforce step/call/token/time/hourly-action budgets and canonical-digest loop stop."""
    if len(trajectory) >= limits.max_steps:
        return BudgetGuardrailResult(
            allowed=False,
            escalate=True,
            reason=f"Step budget exceeded ({len(trajectory)} >= {limits.max_steps}).",
        )
    if len(trajectory) >= limits.max_tool_calls:
        return BudgetGuardrailResult(
            allowed=False,
            escalate=True,
            reason=f"Tool-call budget exceeded ({len(trajectory)} >= {limits.max_tool_calls}).",
        )
    total_tokens = sum(step.tokens_used for step in trajectory)
    if total_tokens >= limits.max_tokens:
        return BudgetGuardrailResult(
            allowed=False,
            escalate=True,
            reason=f"Token budget exceeded ({total_tokens} >= {limits.max_tokens}).",
        )
    if elapsed_seconds > limits.max_wall_clock_seconds:
        return BudgetGuardrailResult(
            allowed=False,
            escalate=True,
            reason=(
                f"Wall-clock budget exceeded ({elapsed_seconds:.1f}s > "
                f"{limits.max_wall_clock_seconds:.1f}s)."
            ),
        )
    if hour_action_count >= limits.max_actions_per_hour_per_incident:
        return BudgetGuardrailResult(
            allowed=False,
            escalate=True,
            reason=(
                f"Hourly action cap exceeded ({hour_action_count} >= "
                f"{limits.max_actions_per_hour_per_incident})."
            ),
        )

    repeats = sum(1 for step in trajectory if step.input_digest == proposed_digest)
    if repeats >= limits.loop_repeat_threshold:
        return BudgetGuardrailResult(
            allowed=False,
            escalate=True,
            reason=(
                f"Loop detected: canonical digest {proposed_digest[:12]} repeated "
                f"{repeats} times (threshold={limits.loop_repeat_threshold}); escalating."
            ),
        )
    return BudgetGuardrailResult(allowed=True, escalate=False)

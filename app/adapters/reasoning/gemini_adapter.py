"""Gemini ReasoningPort adapter with E05-A DLP sanitization, circuit breaker & R16 output gate."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from app.adapters.reasoning.rules_adapter import RulesReasoningAdapter
from app.adapters.storage.privacy_sanitizer import Denied, sanitize_for_purpose
from app.core.domain.enums import Role
from app.core.domain.models import Attribution, TrajectoryStep
from app.core.policies.guardrails import validate_model_output
from app.core.ports.reasoning import ReasoningPort, ReasoningProposal

GeminiCallFn = Callable[[str], Awaitable[tuple[str, int]]]
GeminiKeyedCallFn = Callable[[str, str], Awaitable[tuple[str, int]]]

_SYSTEM_PROMPT = (
    "You are an SRE root-cause attribution assistant. Output ONLY valid JSON matching: "
    '{"object_kind": str, "object_name": str, "field": str, "previous_value": str, '
    '"current_value": str, "change_event": str, "evidence_ids": [str], '
    '"ruled_out": [str], "needs_review": bool, "missing_evidence": [str], "narrative": str}. '
    "Cite ONLY evidence_ids present in the input. Never include percentage probabilities."
)


def _digest(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class GeminiReasoningAdapter(ReasoningPort):
    """Google Gemini adapter guarded by E05-A DLP, circuit breaker, and R16 OutputGuardrail."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_keys: Sequence[str] | None = None,
        model_name: str = "gemini-2.5-flash",
        timeout_seconds: float = 15.0,
        circuit_breaker_failures: int = 3,
        circuit_breaker_reset_seconds: float = 60.0,
        fallback: ReasoningPort | None = None,
        call_fn: GeminiCallFn | None = None,
        keyed_call_fn: GeminiKeyedCallFn | None = None,
    ) -> None:
        raw_keys: list[str] = []
        if api_keys is not None:
            raw_keys.extend(k.strip() for k in api_keys if k and k.strip())
        primary = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")
        if primary:
            raw_keys.extend(k.strip() for k in primary.split(",") if k.strip())
        if api_keys is None and api_key is None:
            extra = os.environ.get("GEMINI_API_KEYS", "")
            if extra:
                raw_keys.extend(k.strip() for k in extra.split(",") if k.strip())
        self._api_keys: tuple[str, ...] = tuple(dict.fromkeys(raw_keys))
        self._active_key_index = 0
        self._api_key = self._api_keys[0] if self._api_keys else ""
        self.model_version = model_name
        self._timeout_seconds = timeout_seconds
        self._cb_threshold = circuit_breaker_failures
        self._cb_reset_seconds = circuit_breaker_reset_seconds
        self._consecutive_failures = 0
        self._cb_opened_at: float | None = None
        self._fallback = fallback or RulesReasoningAdapter()
        self._call_fn = call_fn
        self._keyed_call_fn = keyed_call_fn

    def _is_circuit_open(self) -> bool:
        if self._consecutive_failures < self._cb_threshold:
            return False
        if self._cb_opened_at is None:
            return True
        if (time.monotonic() - self._cb_opened_at) >= self._cb_reset_seconds:
            self._consecutive_failures = 0
            self._cb_opened_at = None
            return False
        return True

    def _record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self._cb_threshold and self._cb_opened_at is None:
            self._cb_opened_at = time.monotonic()

    async def _default_call_gemini_with_key(self, prompt: str, key: str) -> tuple[str, int]:
        from google import genai
        from google.genai import types

        def _invoke() -> tuple[str, int]:
            client = genai.Client(api_key=key)
            resp = client.models.generate_content(
                model=self.model_version,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=_SYSTEM_PROMPT,
                    response_mime_type="application/json",
                ),
            )
            text = resp.text or "{}"
            usage = getattr(resp, "usage_metadata", None)
            tokens = int(getattr(usage, "total_token_count", 0) or 0)
            return text, tokens

        return await asyncio.to_thread(_invoke)

    async def _invoke_with_key_fallback(self, prompt: str) -> tuple[str, int]:
        if self._call_fn is not None and self._keyed_call_fn is None:
            return await asyncio.wait_for(
                self._call_fn(prompt), timeout=self._timeout_seconds
            )
        keys = self._api_keys or (self._api_key,)
        caller = self._keyed_call_fn or self._default_call_gemini_with_key
        last_exc: Exception | None = None
        start_idx = self._active_key_index
        total = len(keys)
        for offset in range(total):
            idx = (start_idx + offset) % total
            key = keys[idx]
            try:
                result = await asyncio.wait_for(
                    caller(prompt, key), timeout=self._timeout_seconds
                )
                self._active_key_index = idx
                return result
            except Exception as exc:
                last_exc = exc
                self._active_key_index = (idx + 1) % total
        assert last_exc is not None
        raise last_exc

    async def _fallback_proposal(
        self,
        context: dict[str, Any],
        allowed_tools: tuple[str, ...],
        remaining_budget: dict[str, int],
        reason: str,
    ) -> ReasoningProposal:
        fb = await self._fallback.step(context, allowed_tools, remaining_budget)
        return ReasoningProposal(
            attribution=fb.attribution,
            needs_review=fb.needs_review,
            missing_evidence=fb.missing_evidence,
            narrative=f"[DEGRADED: {reason}] {fb.narrative}",
            trajectory_steps=fb.trajectory_steps,
            degraded=True,
        )

    async def step(
        self,
        context: dict[str, Any],
        allowed_tools: tuple[str, ...],
        remaining_budget: dict[str, int],
    ) -> ReasoningProposal:
        start = time.monotonic()
        role_raw = context.get("principal_role", Role.SRE.value)
        role = role_raw if isinstance(role_raw, Role) else Role(str(role_raw))

        sanitized = sanitize_for_purpose(
            context,
            principal_role=role,
            destination="hosted_llm",
            purpose="incident_attribution",
        )
        if isinstance(sanitized, Denied):
            step_rec = TrajectoryStep(
                step_index=int(context.get("step_index", 0)),
                input_digest=_digest({"denied": sanitized.rule_triggered}),
                reasoning_summary=f"DLP egress blocked: {sanitized.rule_triggered}",
                tool_name="request_human_review"
                if "request_human_review" in allowed_tools
                else "",
                tool_args={"rule": sanitized.rule_triggered},
                tool_result_summary="DLP_DENIED",
                guard_decisions=(f"DLP_DENIED:{sanitized.rule_triggered}",),
                duration_ms=(time.monotonic() - start) * 1000.0,
                tokens_used=0,
                model_version=self.model_version,
            )
            return ReasoningProposal(
                attribution=None,
                needs_review=True,
                missing_evidence=("egress_blocked_by_dlp",),
                narrative=sanitized.reason,
                trajectory_steps=(step_rec,),
                degraded=True,
            )

        if self._is_circuit_open():
            return await self._fallback_proposal(
                context, allowed_tools, remaining_budget, "gemini_circuit_open"
            )
        if not self._api_keys and self._call_fn is None and self._keyed_call_fn is None:
            return await self._fallback_proposal(
                context, allowed_tools, remaining_budget, "gemini_api_key_missing"
            )

        prompt = json.dumps(sanitized.data, sort_keys=True, default=str)
        digest = _digest(sanitized.data)

        try:
            raw_json, tokens_used = await self._invoke_with_key_fallback(prompt)
            self._consecutive_failures = 0
            self._cb_opened_at = None
        except Exception as exc:
            self._record_failure()
            return await self._fallback_proposal(
                context,
                allowed_tools,
                remaining_budget,
                f"gemini_error:{type(exc).__name__}",
            )

        known_ev = frozenset(
            str(x)
            for key in ("metric_ids", "log_ids", "span_ids", "evidence_ids")
            for x in context.get(key, ())
        )
        known_entities = frozenset(str(x) for x in context.get("known_entities", ()))
        out_check = validate_model_output(raw_json, known_ev, known_entities)
        if not out_check.valid or out_check.parsed is None:
            step_rec = TrajectoryStep(
                step_index=int(context.get("step_index", 0)),
                input_digest=digest,
                reasoning_summary=f"Output guardrail rejected Gemini response: {out_check.reason}",
                tool_name="request_human_review"
                if "request_human_review" in allowed_tools
                else "",
                tool_args={"reason": out_check.reason},
                tool_result_summary="OUTPUT_REJECTED",
                guard_decisions=(f"OUTPUT_REJECTED:{out_check.reason}",),
                duration_ms=(time.monotonic() - start) * 1000.0,
                tokens_used=tokens_used,
                model_version=self.model_version,
            )
            return ReasoningProposal(
                attribution=None,
                needs_review=True,
                missing_evidence=("valid_llm_output",),
                narrative=f"LLM output rejected by R16 OutputGuardrail: {out_check.reason}",
                trajectory_steps=(step_rec,),
                degraded=True,
            )

        parsed = out_check.parsed
        needs_review = bool(parsed.get("needs_review", False))
        missing_ev = tuple(str(x) for x in parsed.get("missing_evidence", ()))
        attribution = None
        if not needs_review:
            attribution = Attribution(
                object_kind=str(parsed.get("object_kind", "")),
                object_name=str(parsed.get("object_name", "")),
                field=str(parsed.get("field", "")),
                previous_value=str(parsed.get("previous_value", "")),
                current_value=str(parsed.get("current_value", "")),
                change_event=str(parsed.get("change_event", "")),
                actor=self.model_version,
                ruled_out=tuple(str(x) for x in parsed.get("ruled_out", ())),
                evidence_ids=tuple(str(x) for x in parsed.get("evidence_ids", ())),
                missing_evidence=missing_ev,
                needs_review=False,
            )

        narrative = str(parsed.get("narrative", "Gemini attribution completed."))
        step_rec = TrajectoryStep(
            step_index=int(context.get("step_index", 0)),
            input_digest=digest,
            reasoning_summary=narrative,
            tool_name="propose_attribution"
            if not needs_review and "propose_attribution" in allowed_tools
            else "request_human_review",
            tool_args={"evidence_ids": list(parsed.get("evidence_ids", ()))},
            tool_result_summary="NEEDS_REVIEW" if needs_review else "ATTRIBUTED",
            guard_decisions=("DLP_OK", "OUTPUT_OK"),
            duration_ms=(time.monotonic() - start) * 1000.0,
            tokens_used=tokens_used,
            model_version=self.model_version,
        )
        return ReasoningProposal(
            attribution=attribution,
            needs_review=needs_review,
            missing_evidence=missing_ev,
            narrative=narrative,
            trajectory_steps=(step_rec,),
            degraded=False,
        )

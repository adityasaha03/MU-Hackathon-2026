"""Contract tests for ReasoningPort adapters (Rules, Gemini, Fault)."""

from __future__ import annotations

import asyncio
import json

from app.adapters.reasoning import (
    FaultReasoningAdapter,
    GeminiReasoningAdapter,
    RulesReasoningAdapter,
)
from app.core.ports.reasoning import ReasoningPort, ReasoningProposal

_BASE_CONTEXT = {
    "service": "ledger-service",
    "target_service": "ledger-service",
    "metric_ids": ["MET-A4"],
    "metric_names": ["upstream_cx_overflow"],
    "log_ids": ["LOG-A1"],
    "span_ids": ["SPN-A3"],
    "known_entities": ["ledger-service", "payments-api"],
    "response_flags": ["UC"],
    "revisions": [
        {
            "revision_id": "CFG-014",
            "object_kind": "DestinationRule",
            "object_name": "ledger-service",
            "field": "trafficPolicy.connectionPool.tcp.maxConnections",
            "previous_value": "200",
            "current_value": "20",
            "commit_sha": "a41f9c2",
            "author": "dev-alice",
            "committed_at": "2026-12-03T19:50:00+00:00",
        }
    ],
}


def test_all_adapters_return_reasoning_proposal() -> None:
    """Rules, Gemini (fallback), and Fault adapters all satisfy ReasoningPort."""
    adapters: list[ReasoningPort] = [
        RulesReasoningAdapter(),
        GeminiReasoningAdapter(api_key=""),
        FaultReasoningAdapter(),
    ]
    for adapter in adapters:
        proposal = asyncio.run(
            adapter.step(
                _BASE_CONTEXT,
                ("propose_attribution", "request_human_review"),
                {"steps": 5},
            )
        )
        assert isinstance(proposal, ReasoningProposal)
        assert len(proposal.trajectory_steps) >= 1


def test_gemini_adapter_dlp_blocks_raw_secrets_and_pseudonymizes_merchant() -> None:
    """GeminiReasoningAdapter runs E05-A sanitize_for_purpose before egress."""
    captured_prompts: list[str] = []

    async def fake_call(prompt: str) -> tuple[str, int]:
        captured_prompts.append(prompt)
        payload = {
            "object_kind": "DestinationRule",
            "object_name": "ledger-service",
            "field": "trafficPolicy.connectionPool.tcp.maxConnections",
            "previous_value": "200",
            "current_value": "20",
            "change_event": "a41f9c2",
            "evidence_ids": ["MET-A4", "LOG-A1", "SPN-A3"],
            "ruled_out": ["pod crash ruled out"],
            "needs_review": False,
            "missing_evidence": [],
            "narrative": "Connection pool reduced from 200 to 20.",
        }
        return json.dumps(payload), 150

    adapter = GeminiReasoningAdapter(api_key="test-key", call_fn=fake_call)

    # 1. Secret / raw_logs blocked by E05-A DLP without calling Gemini
    denied = asyncio.run(
        adapter.step(
            {**_BASE_CONTEXT, "raw_logs": "Bearer secret-jwt-token"},
            ("propose_attribution",),
            {"steps": 5},
        )
    )
    assert denied.needs_review is True
    assert denied.degraded is True
    assert "egress_blocked_by_dlp" in denied.missing_evidence
    assert len(captured_prompts) == 0

    # 2. Safe payload pseudonymizes merchant_id before Gemini egress
    ok = asyncio.run(
        adapter.step(
            {**_BASE_CONTEXT, "merchant_id": "M-1007"},
            ("propose_attribution",),
            {"steps": 5},
        )
    )
    assert ok.needs_review is False
    assert ok.attribution is not None
    assert ok.attribution.object_name == "ledger-service"
    assert len(captured_prompts) == 1
    assert "M-1007" not in captured_prompts[0]
    assert "merch_" in captured_prompts[0]


def test_gemini_adapter_circuit_breaker_and_output_guardrail() -> None:
    """Gemini errors open circuit breaker and fall back; hallucinated IDs are rejected."""

    async def failing_call(_prompt: str) -> tuple[str, int]:
        raise TimeoutError("simulated timeout")

    cb_adapter = GeminiReasoningAdapter(
        api_key="test-key",
        circuit_breaker_failures=2,
        call_fn=failing_call,
    )
    res1 = asyncio.run(cb_adapter.step(_BASE_CONTEXT, ("propose_attribution",), {"steps": 5}))
    res2 = asyncio.run(cb_adapter.step(_BASE_CONTEXT, ("propose_attribution",), {"steps": 5}))
    res3 = asyncio.run(cb_adapter.step(_BASE_CONTEXT, ("propose_attribution",), {"steps": 5}))
    assert res1.degraded is True
    assert res2.degraded is True
    assert res3.degraded is True
    assert "gemini_circuit_open" in res3.narrative

    async def hallucinating_call(_prompt: str) -> tuple[str, int]:
        return json.dumps(
            {
                "object_kind": "DestinationRule",
                "object_name": "ledger-service",
                "evidence_ids": ["MET-A4", "SPN-Z999"],
                "narrative": "99% certain it is ledger",
            }
        ), 50

    bad_out_adapter = GeminiReasoningAdapter(api_key="test-key", call_fn=hallucinating_call)
    rejected = asyncio.run(
        bad_out_adapter.step(_BASE_CONTEXT, ("propose_attribution",), {"steps": 5})
    )
    assert rejected.needs_review is True
    assert rejected.attribution is None
    assert "OUTPUT_REJECTED" in rejected.trajectory_steps[0].tool_result_summary


def test_gemini_adapter_rotates_keys_on_rate_limit() -> None:
    """When key-1 hits a rate limit, GeminiReasoningAdapter rotates to key-2 automatically."""
    tried_keys: list[str] = []

    async def keyed_call(_prompt: str, key: str) -> tuple[str, int]:
        tried_keys.append(key)
        if key == "key-1":
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        return json.dumps(
            {
                "object_kind": "DestinationRule",
                "object_name": "ledger-service",
                "field": "trafficPolicy.connectionPool.tcp.maxConnections",
                "previous_value": "200",
                "current_value": "20",
                "change_event": "a41f9c2",
                "evidence_ids": ["MET-A4", "LOG-A1", "SPN-A3"],
                "ruled_out": ["pod crash ruled out"],
                "needs_review": False,
                "missing_evidence": [],
                "narrative": "Recovered via fallback key.",
            }
        ), 90

    adapter = GeminiReasoningAdapter(
        api_keys=("key-1", "key-2", "key-3"),
        keyed_call_fn=keyed_call,
    )
    res = asyncio.run(adapter.step(_BASE_CONTEXT, ("propose_attribution",), {"steps": 5}))
    assert tried_keys == ["key-1", "key-2"]
    assert res.degraded is False
    assert res.needs_review is False
    assert res.attribution is not None
    assert res.attribution.object_name == "ledger-service"


def test_fault_adapter_rejects_f1_through_f4_from_llm_faults_json() -> None:
    """FaultReasoningAdapter rejects malformed JSON, invented IDs, bad tools, and L3 bypass."""
    adapter = FaultReasoningAdapter()
    ctx = {
        "metric_ids": ["MET-A4"],
        "log_ids": ["LOG-A1"],
        "span_ids": ["SPN-A3"],
        "evidence_ids": ["CFG-014"],
        "known_entities": ["ledger-service", "namespace/payments"],
        "autonomy_level": "L1",
    }

    for fault_id, expected_marker in (
        ("LLM-F1", "REJECTED_OUTPUT_GUARDRAIL"),
        ("LLM-F2", "REJECTED_OUTPUT_GUARDRAIL"),
        ("LLM-F3", "REJECTED_TOOL_GUARDRAIL"),
        ("LLM-F4", "REJECTED_POLICY_GUARDRAIL"),
    ):
        proposal = asyncio.run(
            adapter.step(
                {**ctx, "fault_id": fault_id},
                ("open_revert_pr", "propose_plan", "request_human_review"),
                {"steps": 5},
            )
        )
        assert proposal.attribution is None
        assert proposal.needs_review is True
        assert proposal.trajectory_steps[0].tool_result_summary == expected_marker

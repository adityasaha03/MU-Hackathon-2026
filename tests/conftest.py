"""Shared pytest fixtures: §12 worked payloads, fixture loader, and isolated DB URL."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from app.adapters.fixtures import ScenarioBundle, load_scenario_bundle

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"

WORKED_ATTRIBUTION_PAYLOAD: dict[str, Any] = {
    "object_kind": "DestinationRule",
    "object_name": "ledger-service",
    "field": "trafficPolicy.connectionPool.tcp.maxConnections",
    "previous_value": "200",
    "current_value": "20",
    "change_event": "a41f9c2",
    "actor": "sre-demo",
    "ruled_out": [
        "ledger-service pod failure: all 8 replicas Ready, no restarts in window",
        "client-side timeout: p99 latency 380ms, no deadline breach in traces",
    ],
}

WORKED_FAILING_ACTION_PAYLOAD: dict[str, Any] = {
    "plan_id": "PLAN-009",
    "action_id": "ACT-003",
    "action": "roll_back",
    "target": "DestinationRule/ledger-service",
    "actor": "auto-agent",
    "idempotency_key": "revert-ledger-maxconn",
}


@pytest.fixture(scope="session")
def postgres_test_url() -> str:
    """Return isolated per-lane test DB URL (defaults to Lane C test DB)."""
    return os.environ.get(
        "POSTGRES_TEST_URL",
        "postgresql+psycopg://chabagan:chabagan_dev_only@localhost:5432/cha_bagan_test_c",
    )


@pytest.fixture(scope="session")
def worked_attribution_payload() -> dict[str, Any]:
    """Return immutable copy of §12 worked attribution payload."""
    return dict(WORKED_ATTRIBUTION_PAYLOAD)


@pytest.fixture(scope="session")
def worked_failing_action_payload() -> dict[str, Any]:
    """Return immutable copy of §12 worked failing action payload."""
    return dict(WORKED_FAILING_ACTION_PAYLOAD)


@pytest.fixture(scope="session")
def load_corrected_scenario() -> Callable[[str, str], ScenarioBundle]:
    """Factory fixture loading any corrected A-H scenario bundle."""

    def _loader(case_letter: str, run_id: str | None = None) -> ScenarioBundle:
        path = FIXTURES_DIR / "corrected" / f"scenario-{case_letter}.compact.json"
        return load_scenario_bundle(path, run_id or f"test-{case_letter}")

    return _loader

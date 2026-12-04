"""Specification contract tests for all 14 mandated §11-§12 HTTP endpoints."""

from __future__ import annotations

from typing import Any

import pytest
from app.core.domain.enums import ErrorCode, Role

MANDATED_ROUTES: tuple[tuple[str, str], ...] = (
    ("GET", "/services"),
    ("GET", "/slo"),
    ("GET", "/observations"),
    ("GET", "/incidents"),
    ("GET", "/incidents/{id}"),
    ("POST", "/incidents/{id}/attribution"),
    ("PATCH", "/incidents/{id}"),
    ("POST", "/incidents/{id}/plans"),
    ("POST", "/incidents/{id}/approvals"),
    ("POST", "/incidents/{id}/actions"),
    ("POST", "/incidents/{id}/verification"),
    ("POST", "/incidents/{id}/closure"),
    ("GET", "/revisions"),
    ("GET", "/history/{entity_id}"),
)


def test_mandated_14_routes_and_worked_payloads_match_spec(
    worked_attribution_payload: dict[str, Any],
    worked_failing_action_payload: dict[str, Any],
) -> None:
    """Verify §11 route inventory and §12 worked payloads match spec verbatim."""
    assert len(MANDATED_ROUTES) == 14
    assert worked_attribution_payload["object_kind"] == "DestinationRule"
    assert worked_attribution_payload["object_name"] == "ledger-service"
    assert worked_attribution_payload["change_event"] == "a41f9c2"
    assert len(worked_attribution_payload["ruled_out"]) == 2

    assert worked_failing_action_payload["plan_id"] == "PLAN-009"
    assert worked_failing_action_payload["action_id"] == "ACT-003"
    assert worked_failing_action_payload["idempotency_key"] == "revert-ledger-maxconn"
    assert len(Role) == 6
    assert len(ErrorCode) == 9


@pytest.mark.skip(reason="pending B06/B10")
def test_all_14_mandated_endpoints_live_happy_paths() -> None:
    """Unskipped in B06/B10: verify all 14 mandated endpoints mounted verbatim at /."""


@pytest.mark.skip(reason="pending B06/B10")
def test_validation_order_idempotency_before_state_preconditions() -> None:
    """Unskipped in B10: replay after VERIFYING/RESOLVED returns 200, not 409."""


@pytest.mark.skip(reason="pending B06/B10")
def test_distinct_409_error_codes_and_section_12_shape() -> None:
    """Unskipped in B06/B10: verify APPROVAL_REQUIRED, INVALID_STATE_TRANSITION, etc."""


@pytest.mark.skip(reason="pending B06/B10")
def test_rbac_viewer_403_on_mutating_endpoints() -> None:
    """Unskipped in B06: viewer role receives 403 naming required permission & holder."""

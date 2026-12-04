"""Idempotent reference, actor, topology, and default SLO seeder (DB_SCHEMA.md §5)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text

from app.adapters.storage.postgres import PostgresDatabase

_BASELINE_SERVICES: tuple[dict[str, Any], ...] = (
    {
        "id": "gateway-edge",
        "name": "API Gateway Edge",
        "owning_team": "TEAM-PLATFORM",
        "on_edge_path": True,
        "control_plane_objects": ["EnvoyFilter/gateway-edge", "VirtualService/payments-api"],
    },
    {
        "id": "payments-api",
        "name": "Payments API",
        "owning_team": "TEAM-PAYMENTS",
        "on_edge_path": True,
        "control_plane_objects": ["Deployment/payments-api", "VirtualService/payments-api"],
    },
    {
        "id": "ledger-service",
        "name": "Ledger Service",
        "owning_team": "TEAM-LEDGER",
        "on_edge_path": True,
        "control_plane_objects": [
            "DestinationRule/ledger-service",
            "Deployment/ledger-service",
        ],
    },
    {
        "id": "kyc-service",
        "name": "KYC Verification Service",
        "owning_team": "TEAM-RISK",
        "on_edge_path": True,
        "control_plane_objects": ["Deployment/kyc-service"],
    },
    {
        "id": "fx-rates-service",
        "name": "FX Rates Service",
        "owning_team": "TEAM-SETTLEMENT",
        "on_edge_path": True,
        "control_plane_objects": ["Deployment/fx-rates-service", "FeatureFlag/fx-live-feed"],
    },
    {
        "id": "settlement-service",
        "name": "Settlement Batch Service",
        "owning_team": "TEAM-SETTLEMENT",
        "on_edge_path": False,
        "control_plane_objects": ["Deployment/settlement-service"],
    },
    {
        "id": "notification-service",
        "name": "Notification Dispatch Service",
        "owning_team": "TEAM-PLATFORM",
        "on_edge_path": False,
        "control_plane_objects": ["Deployment/notification-service"],
    },
    {
        "id": "fx-rates-cache",
        "name": "FX Rates Cache",
        "owning_team": "TEAM-SETTLEMENT",
        "on_edge_path": False,
        "control_plane_objects": ["StatefulSet/fx-rates-cache"],
    },
)

_BASELINE_DEPENDENCIES: tuple[tuple[str, str, str, bool], ...] = (
    ("gateway-edge", "payments-api", "/v1/payments/*", True),
    ("payments-api", "ledger-service", "/v1/ledger/post", True),
    ("payments-api", "kyc-service", "/v1/kyc/check", True),
    ("payments-api", "fx-rates-service", "/v1/fx/quote", True),
    ("fx-rates-service", "fx-rates-cache", "cache:get", False),
    ("payments-api", "settlement-service", "/v1/settlement/enqueue", False),
    ("payments-api", "notification-service", "/v1/notify/send", False),
)

_TEAM_MAP: dict[str, list[str]] = {
    "service_owner": ["TEAM-PAYMENTS", "TEAM-LEDGER"],
}


def _load_roles_config(config_dir: Path) -> list[dict[str, Any]]:
    raw = yaml.safe_load((config_dir / "roles.yaml").read_text(encoding="utf-8"))
    roles_dict = raw.get("roles", {})
    actors: list[dict[str, Any]] = []
    for role_name, info in roles_dict.items():
        actors.append(
            {
                "actor_id": str(info["actor_id"]),
                "role": str(role_name),
                "display_name": str(info["display_name"]),
                "owned_teams": _TEAM_MAP.get(str(role_name), []),
            }
        )
    return actors


def _load_default_slo_config(config_dir: Path) -> dict[str, Any]:
    raw = yaml.safe_load((config_dir / "slo.yaml").read_text(encoding="utf-8"))
    return dict(raw["default"])


def seed_database(
    db: PostgresDatabase,
    *,
    config_dir: Path | None = None,
) -> dict[str, int]:
    """Idempotently seed baseline services, dependencies, actors, and edge SLO configs."""
    cfg_root = config_dir or Path("config")
    actors = _load_roles_config(cfg_root)
    slo_default = _load_default_slo_config(cfg_root)

    counts = {
        "services": 0,
        "dependencies": 0,
        "demo_actors": 0,
        "slo_configs": 0,
    }

    with db.transaction() as conn:
        conn.execute(
            text(
                """
                INSERT INTO audit_sequence_state (singleton_id, last_seq)
                VALUES (1, 0)
                ON CONFLICT (singleton_id) DO NOTHING
                """
            )
        )

        for svc in _BASELINE_SERVICES:
            conn.execute(
                text(
                    """
                    INSERT INTO services (
                        id, name, owning_team, on_edge_path, control_plane_objects
                    )
                    VALUES (
                        :id, :name, :owning_team, :on_edge_path,
                        CAST(:control_plane_objects AS jsonb)
                    )
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "id": svc["id"],
                    "name": svc["name"],
                    "owning_team": svc["owning_team"],
                    "on_edge_path": svc["on_edge_path"],
                    "control_plane_objects": json.dumps(svc["control_plane_objects"]),
                },
            )
            counts["services"] += 1

        for caller, callee, route_pattern, critical in _BASELINE_DEPENDENCIES:
            conn.execute(
                text(
                    """
                    INSERT INTO service_dependencies (
                        run_scope, caller_service_id, callee_service_id,
                        route_pattern, is_edge_critical
                    )
                    VALUES (
                        'default', :caller, :callee, :route_pattern, :is_edge_critical
                    )
                    ON CONFLICT (
                        run_scope,
                        caller_service_id,
                        callee_service_id,
                        COALESCE(route_pattern, '')
                    ) DO NOTHING
                    """
                ),
                {
                    "caller": caller,
                    "callee": callee,
                    "route_pattern": route_pattern,
                    "is_edge_critical": critical,
                },
            )
            counts["dependencies"] += 1

        for actor in actors:
            conn.execute(
                text(
                    """
                    INSERT INTO demo_actors (actor_id, role, display_name, owned_teams)
                    VALUES (
                        :actor_id, :role, :display_name, CAST(:owned_teams AS jsonb)
                    )
                    ON CONFLICT (actor_id) DO NOTHING
                    """
                ),
                {
                    "actor_id": actor["actor_id"],
                    "role": actor["role"],
                    "display_name": actor["display_name"],
                    "owned_teams": json.dumps(actor["owned_teams"]),
                },
            )
            counts["demo_actors"] += 1

        exclusions = list(slo_default["exclusions"])
        burn_tiers = list(slo_default["burn_rate_tiers"])
        objective = float(slo_default["objective"])
        window_days = int(slo_default["window_days"])
        strategy = str(slo_default["budgeting_strategy"])
        min_requests = int(slo_default["low_traffic_guard"]["min_eligible_requests"])
        page_burn_rate = float(burn_tiers[0]["burn_rate_threshold"])

        for svc in _BASELINE_SERVICES:
            if not svc["on_edge_path"]:
                continue
            slo_id = f"SLO-{svc['id']}"
            snapshot = {
                "id": slo_id,
                "service": svc["id"],
                "objective": str(objective),
                "window_days": window_days,
                "strategy": strategy,
                "latency_target_ms": 500,
                "low_traffic_min_requests": min_requests,
                "config_version": 1,
                "page_windows": burn_tiers,
                "exclusions": exclusions,
            }
            conn.execute(
                text(
                    """
                    INSERT INTO slo_configs (
                        id, service, objective, window_days, exclusions,
                        page_burn_rate, page_windows, latency_target_ms,
                        low_traffic_min_requests, strategy, config_version
                    )
                    VALUES (
                        :id, :service, :objective, :window_days,
                        CAST(:exclusions AS jsonb), :page_burn_rate,
                        CAST(:page_windows AS jsonb), 500,
                        :low_traffic_min_requests, :strategy, 1
                    )
                    ON CONFLICT (service) DO NOTHING
                    """
                ),
                {
                    "id": slo_id,
                    "service": svc["id"],
                    "objective": objective,
                    "window_days": window_days,
                    "exclusions": json.dumps(exclusions),
                    "page_burn_rate": page_burn_rate,
                    "page_windows": json.dumps(burn_tiers),
                    "low_traffic_min_requests": min_requests,
                    "strategy": strategy,
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO slo_config_history (
                        slo_id, config_version, config_snapshot, changed_by
                    )
                    VALUES (
                        :slo_id, 1, CAST(:config_snapshot AS jsonb), 'system-seed'
                    )
                    ON CONFLICT (slo_id, config_version) DO NOTHING
                    """
                ),
                {
                    "slo_id": slo_id,
                    "config_snapshot": json.dumps(snapshot),
                },
            )
            counts["slo_configs"] += 1

    return counts


def main() -> None:
    db = PostgresDatabase(prefer_pooled=False)
    try:
        result = seed_database(db)
        print(f"Seeded baseline reference data: {json.dumps(result)}")
    finally:
        db.dispose()


if __name__ == "__main__":
    main()

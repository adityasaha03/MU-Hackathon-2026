"""Liveness and dependency-aware readiness probes for HAProxy (REQ-025)."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.adapters.storage.postgres import PostgresDatabase
from app.api.validation import error_envelope
from app.core.domain.enums import ErrorCode

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def health_live() -> dict[str, str]:
    """Process liveness probe (200 while FastAPI process is responsive)."""
    return {
        "status": "ok",
        "instance": os.environ.get("API_INSTANCE_ID", "api-local"),
    }


@router.get("/ready")
async def health_ready(request: Request) -> JSONResponse:
    """Readiness probe verifying PostgreSQL connectivity and worker heartbeat status."""
    db: PostgresDatabase | None = getattr(request.app.state, "db", None)
    if db is None:
        return JSONResponse(
            status_code=503,
            content=error_envelope(
                ErrorCode.DEPENDENCY_UNAVAILABLE.value,
                "Database connection pool is not initialized.",
                "Wait for startup or inspect Postgres configuration; HAProxy removes instance.",
            ),
        )

    pg_ok = await db.async_ping()
    if not pg_ok:
        return JSONResponse(
            status_code=503,
            content=error_envelope(
                ErrorCode.DEPENDENCY_UNAVAILABLE.value,
                "PostgreSQL readiness check failed.",
                "Postgres unreachable; manual read-only review required until DB recovers.",
            ),
        )

    worker_info: dict[str, Any] = {"status": "not_reported"}
    try:
        with db.connection() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT worker_id, last_seen_at, queue_depth, oldest_job_age_sec
                    FROM worker_heartbeats
                    ORDER BY last_seen_at DESC
                    LIMIT 1
                    """
                )
            ).first()
        if row is not None:
            m = row._mapping
            worker_info = {
                "status": "ok",
                "worker_id": str(m["worker_id"]),
                "last_seen_at": str(m["last_seen_at"]),
                "queue_depth": int(m["queue_depth"]),
                "oldest_job_age_sec": int(m["oldest_job_age_sec"]),
            }
    except Exception:
        worker_info = {"status": "unavailable"}

    return JSONResponse(
        status_code=200,
        content={
            "status": "ready",
            "instance": os.environ.get("API_INSTANCE_ID", "api-local"),
            "database": "ok",
            "worker": worker_info,
        },
    )

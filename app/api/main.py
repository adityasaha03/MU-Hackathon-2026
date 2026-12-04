"""FastAPI application factory, lifespan, CORS, and §12 error handling (B06)."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.adapters.storage.postgres import PostgresDatabase
from app.adapters.telemetry.self_observability import SelfObservabilityRegistry
from app.api.auth import router as auth_router
from app.api.routes.attribution_revisions import router as attribution_revisions_router
from app.api.routes.health import router as health_router
from app.api.routes.lifecycle import router as lifecycle_router
from app.api.routes.observability import router as observability_router
from app.api.routes.read import router as read_router
from app.api.validation import register_exception_handlers


def create_app(db: PostgresDatabase | None = None) -> FastAPI:
    """Create the CHA-BAGAN OPS AI FastAPI application."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        owns_db = False
        if getattr(application.state, "db", None) is None:
            application.state.db = PostgresDatabase(prefer_pooled=True)
            owns_db = True
        try:
            yield
        finally:
            if owns_db and getattr(application.state, "db", None) is not None:
                application.state.db.dispose()

    application = FastAPI(
        title="CHA-BAGAN OPS AI",
        version="0.1.0",
        description="Autonomous SRE Incident Commander for Kolapata Pay",
        lifespan=lifespan,
    )
    if db is not None:
        application.state.db = db
    application.state.observability = SelfObservabilityRegistry(db=db)

    @application.middleware("http")
    async def _observe_http(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        t0 = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        obs: SelfObservabilityRegistry | None = getattr(
            application.state, "observability", None
        )
        if obs is not None:
            obs.record_http_request(
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                duration_ms=elapsed_ms,
            )
            obs.record_heartbeat("api")
        return response

    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(application)
    application.include_router(health_router)
    application.include_router(auth_router)
    application.include_router(read_router)
    application.include_router(attribution_revisions_router)
    application.include_router(lifecycle_router)
    application.include_router(observability_router)
    return application


app = create_app()

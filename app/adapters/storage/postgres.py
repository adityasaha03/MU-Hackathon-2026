"""PostgreSQL connection pool, transaction boundary, and health probe adapter."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import Connection


def normalize_database_url(raw_url: str) -> str:
    """Normalize postgresql:// or postgres:// URLs to use psycopg3 driver."""
    url = raw_url.strip().strip('"').strip("'")
    if url.startswith("postgresql+psycopg://"):
        return url
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url.removeprefix("postgres://")
    return url


def _read_dotenv_values(env_path: Path | None = None) -> dict[str, str]:
    target = env_path or Path(".env")
    if not target.is_file():
        return {}
    values: dict[str, str] = {}
    for line in target.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def load_database_url(*, prefer_pooled: bool = False, env_path: Path | None = None) -> str:
    """Resolve PostgreSQL URL from environment variables with .env fallback."""
    dotenv = _read_dotenv_values(env_path)
    keys = (
        ("DATABASE_URL_POOLED", "DATABASE_URL", "POSTGRES_URL", "POSTGRES_TEST_URL")
        if prefer_pooled
        else ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_TEST_URL", "DATABASE_URL_POOLED")
    )
    for key in keys:
        candidate = os.environ.get(key) or dotenv.get(key)
        if candidate:
            return normalize_database_url(candidate)
    raise RuntimeError(
        "No PostgreSQL connection URL configured. Set DATABASE_URL or POSTGRES_URL."
    )


class PostgresDatabase:
    """Thread-safe SQLAlchemy QueuePool wrapper for PostgreSQL 16+."""

    def __init__(
        self,
        database_url: str | None = None,
        *,
        prefer_pooled: bool = False,
        pool_size: int = 10,
        max_overflow: int = 10,
    ) -> None:
        resolved = (
            normalize_database_url(database_url)
            if database_url
            else load_database_url(prefer_pooled=prefer_pooled)
        )
        self._engine: Engine = create_engine(
            resolved,
            pool_pre_ping=True,
            pool_size=pool_size,
            max_overflow=max_overflow,
            future=True,
        )

    @property
    def engine(self) -> Engine:
        return self._engine

    @contextmanager
    def connection(self) -> Iterator[Connection]:
        """Borrow a pooled connection without opening a transaction."""
        with self._engine.connect() as conn:
            yield conn

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        """Run work inside a single COMMIT/ROLLBACK database transaction."""
        with self._engine.begin() as conn:
            yield conn

    def ping(self) -> bool:
        """Verify database reachability for /health/ready."""
        try:
            with self._engine.connect() as conn:
                row = conn.execute(text("SELECT 1")).first()
                return bool(row is not None and row[0] == 1)
        except Exception:
            return False

    async def async_ping(self) -> bool:
        """Async wrapper around ping() for FastAPI health routes."""
        return await asyncio.to_thread(self.ping)

    def execute_scalar(self, sql: str, params: dict[str, Any] | None = None) -> Any:
        """Execute a lightweight read query and return scalar result."""
        with self._engine.connect() as conn:
            return conn.execute(text(sql), params or {}).scalar()

    def dispose(self) -> None:
        """Dispose pooled connections cleanly on shutdown."""
        self._engine.dispose()

"""4-source ChangeEventPort adapter (git, gitops, k8s_audit, feature_flag) for R10."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from app.adapters.storage.postgres import PostgresDatabase
from app.core.domain.enums import ChangeSource
from app.core.domain.models import ConfigRevision
from app.core.ports.changes import ChangeBatch

ALL_CHANGE_SOURCES: tuple[ChangeSource, ...] = (
    ChangeSource.GIT,
    ChangeSource.GITOPS,
    ChangeSource.K8S_AUDIT,
    ChangeSource.FEATURE_FLAG,
)

SourceProvider = Callable[[], Sequence[ConfigRevision]]


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class MultiSourceChangeEventAdapter:
    """Queries all 4 normalized change sources and preserves actor/sync metadata."""

    def __init__(
        self,
        db: PostgresDatabase | None = None,
        *,
        providers: Mapping[ChangeSource, SourceProvider] | None = None,
    ) -> None:
        self._db = db
        self._providers: dict[ChangeSource, SourceProvider] = dict(providers or {})

    def _query_db_source(
        self,
        source: ChangeSource,
        *,
        repository: str | None,
        path: str | None,
        window_start: datetime | None,
        window_end: datetime | None,
    ) -> list[ConfigRevision]:
        if self._db is None:
            return []

        clauses = ["source_type = :source_type"]
        params: dict[str, Any] = {"source_type": source.value}
        if repository:
            clauses.append("repository = :repository")
            params["repository"] = repository
        if path:
            clauses.append("path = :path")
            params["path"] = path
        if window_start is not None:
            clauses.append("committed_at >= :window_start")
            params["window_start"] = _ensure_utc(window_start)
        if window_end is not None:
            clauses.append("committed_at <= :window_end")
            params["window_end"] = _ensure_utc(window_end)

        where_sql = " AND ".join(clauses)
        with self._db.connection() as conn:
            rows = conn.execute(
                text(
                    f"""
                    SELECT external_id, source_type, object_kind, object_name, field,
                           previous_value, current_value, author, merger, service_account,
                           committed_at, synced_at, is_emergency, emergency_change_id,
                           self_heal_enabled
                    FROM config_revisions
                    WHERE {where_sql}
                    ORDER BY committed_at DESC
                    """
                ),
                params,
            ).fetchall()

        results: list[ConfigRevision] = []
        for row in rows:
            m = row._mapping
            committed = m["committed_at"]
            if isinstance(committed, str):
                committed = datetime.fromisoformat(committed.replace("Z", "+00:00"))
            synced = m["synced_at"]
            if isinstance(synced, str):
                synced = datetime.fromisoformat(synced.replace("Z", "+00:00"))
            results.append(
                ConfigRevision(
                    revision_id=str(m["external_id"]),
                    source=ChangeSource(str(m["source_type"])),
                    object_kind=str(m["object_kind"]),
                    object_name=str(m["object_name"]),
                    field_path=str(m["field"]),
                    previous_value=str(m["previous_value"] or ""),
                    current_value=str(m["current_value"]),
                    author=str(m["author"]),
                    merger=str(m["merger"]) if m["merger"] is not None else None,
                    service_account=(
                        str(m["service_account"]) if m["service_account"] is not None else None
                    ),
                    committed_at=_ensure_utc(committed),
                    effective_sync_at=_ensure_utc(synced) if synced is not None else None,
                    is_emergency=bool(m["is_emergency"]),
                    emergency_id=(
                        str(m["emergency_change_id"])
                        if m["emergency_change_id"] is not None
                        else None
                    ),
                    self_heal_managed=bool(m["self_heal_enabled"]),
                )
            )
        return results

    def list_changes_sync(
        self,
        *,
        repository: str | None = None,
        path: str | None = None,
        sources: tuple[ChangeSource, ...] | None = None,
        window_start: datetime | None = None,
        window_end: datetime | None = None,
    ) -> ChangeBatch:
        """Query selected (or all 4) change sources synchronously."""
        target_sources = sources if sources else ALL_CHANGE_SOURCES
        collected: list[ConfigRevision] = []
        unavailable: dict[str, str] = {}

        for src in target_sources:
            try:
                if src in self._providers:
                    items = list(self._providers[src]())
                    if window_start is not None:
                        ws = _ensure_utc(window_start)
                        items = [i for i in items if _ensure_utc(i.committed_at) >= ws]
                    if window_end is not None:
                        we = _ensure_utc(window_end)
                        items = [i for i in items if _ensure_utc(i.committed_at) <= we]
                else:
                    items = self._query_db_source(
                        src,
                        repository=repository,
                        path=path,
                        window_start=window_start,
                        window_end=window_end,
                    )
                collected.extend(items)
            except Exception as exc:
                unavailable[src.value] = f"Source '{src.value}' unavailable: {type(exc).__name__}"

        collected.sort(key=lambda r: _ensure_utc(r.committed_at), reverse=True)
        return ChangeBatch(
            revisions=tuple(collected),
            sources_searched=tuple(target_sources),
            unavailable_sources=unavailable,
        )

    async def list_changes(
        self,
        *,
        repository: str | None = None,
        path: str | None = None,
        sources: tuple[ChangeSource, ...] | None = None,
        window_start: datetime | None = None,
        window_end: datetime | None = None,
    ) -> ChangeBatch:
        """ChangeEventPort method searching all 4 sources concurrently/safely."""
        return await asyncio.to_thread(
            self.list_changes_sync,
            repository=repository,
            path=path,
            sources=sources,
            window_start=window_start,
            window_end=window_end,
        )

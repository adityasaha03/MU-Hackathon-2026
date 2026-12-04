"""4-source ChangeEvent adapters (git, gitops, k8s_audit, feature_flag)."""

from app.adapters.changes.multi_source import (
    ALL_CHANGE_SOURCES,
    MultiSourceChangeEventAdapter,
)

__all__ = [
    "ALL_CHANGE_SOURCES",
    "MultiSourceChangeEventAdapter",
]

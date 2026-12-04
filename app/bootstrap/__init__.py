"""Composition root package exposing AppContainer and config-only port wiring."""

from app.bootstrap.container import (
    AdapterSettings,
    AppContainer,
    DefaultIncidentCommand,
    InAppNotificationAdapter,
    SystemClock,
    build_container,
    load_adapter_config,
)

__all__ = [
    "AdapterSettings",
    "AppContainer",
    "DefaultIncidentCommand",
    "InAppNotificationAdapter",
    "SystemClock",
    "build_container",
    "load_adapter_config",
]

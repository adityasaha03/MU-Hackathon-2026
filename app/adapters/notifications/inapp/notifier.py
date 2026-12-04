"""P0 In-App Notification Adapter (always enabled, deduplicated by dispatch_key)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(frozen=True, slots=True)
class InAppNotification:
    """Persisted/in-memory in-app notification record."""

    event_id: str
    recipient: str
    message: str
    dispatch_key: str
    created_at: datetime


class InAppNotificationAdapter:
    """In-app NotificationPort implementation with dispatch_key idempotency."""

    def __init__(self) -> None:
        self._seen_keys: set[str] = set()
        self.items: list[InAppNotification] = []

    async def deliver(
        self,
        event_id: str,
        recipient: str,
        message: str,
        *,
        dispatch_key: str,
    ) -> bool:
        if dispatch_key in self._seen_keys:
            return False
        self._seen_keys.add(dispatch_key)
        self.items.append(
            InAppNotification(
                event_id=event_id,
                recipient=recipient,
                message=message,
                dispatch_key=dispatch_key,
                created_at=datetime.now(UTC),
            )
        )
        return True

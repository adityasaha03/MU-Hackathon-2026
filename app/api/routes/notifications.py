"""P0 In-App & P2 Optional Telegram notification HTTP routes (B18)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.adapters.notifications.inapp.notifier import InAppNotificationAdapter
from app.adapters.notifications.telegram.notifier import (
    TelegramNotificationAdapter,
    TelegramNotifierConfig,
)
from app.api.auth import Principal, require_permission

router = APIRouter(tags=["notifications"])


class TestNotificationRequest(BaseModel):
    """Payload for POST /notifications/test."""

    recipient: str = "ops-channel"
    message: str = "CHA-BAGAN OPS AI test notification"
    dispatch_key: str = "test-notif-1"


def _get_inapp(request: Request) -> InAppNotificationAdapter:
    adapter: InAppNotificationAdapter | None = getattr(
        request.app.state, "inapp_notifier", None
    )
    if adapter is None:
        adapter = InAppNotificationAdapter()
        request.app.state.inapp_notifier = adapter
    return adapter


def _get_telegram(request: Request) -> TelegramNotificationAdapter:
    adapter: TelegramNotificationAdapter | None = getattr(
        request.app.state, "telegram_notifier", None
    )
    if adapter is None:
        adapter = TelegramNotificationAdapter(TelegramNotifierConfig(enabled=False))
        request.app.state.telegram_notifier = adapter
    return adapter


@router.get("/notifications")
async def list_notifications(
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("read:operational"))],
) -> dict[str, Any]:
    inapp = _get_inapp(request)
    tg = _get_telegram(request)
    return {
        "inapp_count": len(inapp.items),
        "items": [
            {
                "event_id": item.event_id,
                "recipient": item.recipient,
                "message": item.message,
                "dispatch_key": item.dispatch_key,
                "created_at": item.created_at.isoformat(),
            }
            for item in inapp.items
        ],
        "telegram_deliveries": [
            {
                "event_id": rec.event_id,
                "recipient": rec.recipient,
                "dispatch_key": rec.dispatch_key,
                "delivered": rec.delivered,
                "reason": rec.reason,
            }
            for rec in tg.delivery_log
        ],
    }


@router.post("/notifications/test")
async def send_test_notification(
    body: TestNotificationRequest,
    request: Request,
    _principal: Annotated[Principal, Depends(require_permission("notifications:test"))],
) -> dict[str, Any]:
    inapp = _get_inapp(request)
    tg = _get_telegram(request)
    inapp_ok = await inapp.deliver(
        "EVT-TEST",
        body.recipient,
        body.message,
        dispatch_key=f"inapp:{body.dispatch_key}",
    )
    tg_ok = await tg.deliver(
        "EVT-TEST",
        body.recipient,
        body.message,
        dispatch_key=f"tg:{body.dispatch_key}",
    )
    return {
        "inapp_delivered": inapp_ok,
        "telegram_delivered": tg_ok,
    }

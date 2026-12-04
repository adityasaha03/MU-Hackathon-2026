"""EXT-009 (B18): TG01-TG12 P2 Optional Notify-Only Telegram Adapter integration tests."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from app.adapters.notifications.inapp.notifier import InAppNotificationAdapter
from app.adapters.notifications.telegram.notifier import (
    TelegramNotificationAdapter,
    TelegramNotifierConfig,
)
from app.api.auth import issue_token
from app.api.main import create_app
from app.core.domain.enums import Role
from fastapi.testclient import TestClient


def _fake_bot_transport(
    calls: list[dict[str, Any]],
    *,
    status_code: int = 200,
    raise_exc: Exception | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if raise_exc is not None:
            raise raise_exc
        body = json.loads(request.content.decode("utf-8"))
        calls.append({"url": str(request.url), "body": body})
        return httpx.Response(status_code=status_code, json={"ok": status_code == 200})

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_tg01_disabled_by_default_zero_egress() -> None:
    calls: list[dict[str, Any]] = []
    adapter = TelegramNotificationAdapter(
        TelegramNotifierConfig(enabled=False, bot_token="tok", chat_allowlist=frozenset({"-1001"})),
        transport=_fake_bot_transport(calls),
    )
    ok = await adapter.deliver("EVT-1", "-1001", "Incident P1", dispatch_key="k1")
    assert ok is False
    assert calls == []
    assert adapter.delivery_log[-1].reason == "TELEGRAM_DISABLED"


@pytest.mark.asyncio
async def test_tg02_tg03_sanitized_html_and_escaping() -> None:
    calls: list[dict[str, Any]] = []
    adapter = TelegramNotificationAdapter(
        TelegramNotifierConfig(
            enabled=True,
            bot_token="fake-token",
            chat_allowlist=frozenset({"-1001"}),
        ),
        transport=_fake_bot_transport(calls),
    )
    ok = await adapter.deliver(
        "EVT-2",
        "-1001",
        "payments-api <script>alert(1)</script> recovered",
        dispatch_key="k2",
    )
    assert ok is True
    assert len(calls) == 1
    sent_text = calls[0]["body"]["text"]
    assert "<script>" not in sent_text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in sent_text
    assert calls[0]["body"]["parse_mode"] == "HTML"


@pytest.mark.asyncio
async def test_tg04_tg05_dlp_and_allowlist_fail_closed() -> None:
    calls: list[dict[str, Any]] = []
    adapter = TelegramNotificationAdapter(
        TelegramNotifierConfig(
            enabled=True,
            bot_token="fake-token",
            chat_allowlist=frozenset({"-1001"}),
        ),
        transport=_fake_bot_transport(calls),
    )
    # TG04: E05-A DLP secret leak blocked
    ok_dlp = await adapter.deliver(
        "EVT-4",
        "-1001",
        "leaked Bearer sk-live-secret-token-1234567890",
        dispatch_key="k4",
    )
    assert ok_dlp is False
    assert adapter.delivery_log[-1].reason.startswith("DLP_DENIED:")

    # TG05: non-allowlisted chat blocked
    ok_allow = await adapter.deliver(
        "EVT-5",
        "-9999",
        "safe alert summary",
        dispatch_key="k5",
    )
    assert ok_allow is False
    assert adapter.delivery_log[-1].reason == "RECIPIENT_NOT_ALLOWLISTED"
    assert calls == []


@pytest.mark.asyncio
async def test_tg06_tg07_idempotency_and_rate_limit() -> None:
    calls: list[dict[str, Any]] = []
    adapter = TelegramNotificationAdapter(
        TelegramNotifierConfig(
            enabled=True,
            bot_token="fake-token",
            chat_allowlist=frozenset({"-1001"}),
            max_per_minute=2,
        ),
        transport=_fake_bot_transport(calls),
    )
    # TG06: dispatch_key dedup
    assert await adapter.deliver("EVT-6", "-1001", "msg 1", dispatch_key="dup-key") is True
    assert await adapter.deliver("EVT-6", "-1001", "msg 1", dispatch_key="dup-key") is False
    assert adapter.delivery_log[-1].reason == "DUPLICATE_DISPATCH_KEY"

    # TG07: storm rate-limit caps burst
    assert await adapter.deliver("EVT-7a", "-1001", "msg 2", dispatch_key="k7a") is True
    assert await adapter.deliver("EVT-7b", "-1001", "msg 3", dispatch_key="k7b") is False
    assert adapter.delivery_log[-1].reason == "RATE_LIMITED"
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_tg08_tg09_tg10_tg11_outage_notify_only_truncation_inapp() -> None:
    # TG08: Outage/timeout never raises or blocks core
    failing = TelegramNotificationAdapter(
        TelegramNotifierConfig(
            enabled=True,
            bot_token="fake-token",
            chat_allowlist=frozenset({"-1001"}),
        ),
        transport=_fake_bot_transport([], status_code=503),
    )
    assert await failing.deliver("EVT-8a", "-1001", "outage test", dispatch_key="k8a") is False
    assert failing.delivery_log[-1].reason == "HTTP_503"

    net_fail = TelegramNotificationAdapter(
        TelegramNotifierConfig(
            enabled=True,
            bot_token="fake-token",
            chat_allowlist=frozenset({"-1001"}),
        ),
        transport=_fake_bot_transport([], raise_exc=httpx.ConnectTimeout("timeout")),
    )
    assert await net_fail.deliver("EVT-8b", "-1001", "timeout test", dispatch_key="k8b") is False
    assert net_fail.delivery_log[-1].reason.startswith("NETWORK_ERROR:")

    # TG09: Notify-only invariant (no inbound polling or command handler)
    assert not hasattr(net_fail, "get_updates")
    assert not hasattr(net_fail, "handle_command")

    # TG10: Message length bounded <= 4096 chars
    long_msg = TelegramNotificationAdapter.format_sanitized_html(
        event_id="EVT-10",
        title="Long Alert",
        summary="x" * 5000,
    )
    assert len(long_msg) <= 4096

    # TG11: InApp adapter records P0 notification regardless of Telegram
    inapp = InAppNotificationAdapter()
    assert await inapp.deliver("EVT-11", "sre-demo", "P0 alert", dispatch_key="k11") is True
    assert await inapp.deliver("EVT-11", "sre-demo", "P0 alert", dispatch_key="k11") is False
    assert len(inapp.items) == 1


def test_tg12_notifications_http_routes_and_rbac() -> None:
    calls: list[dict[str, Any]] = []
    app = create_app()
    app.state.telegram_notifier = TelegramNotificationAdapter(
        TelegramNotifierConfig(
            enabled=True,
            bot_token="fake-token",
            chat_allowlist=frozenset({"ops-channel"}),
        ),
        transport=_fake_bot_transport(calls),
    )
    client = TestClient(app)

    viewer_token = issue_token(Role.VIEWER)
    sec_token = issue_token(Role.SECURITY_REVIEWER)

    r_forbidden = client.post(
        "/notifications/test",
        json={"recipient": "ops-channel", "message": "hello", "dispatch_key": "tg12"},
        headers={"Authorization": f"Bearer {viewer_token}"},
    )
    assert r_forbidden.status_code == 403

    r_ok = client.post(
        "/notifications/test",
        json={"recipient": "ops-channel", "message": "hello", "dispatch_key": "tg12"},
        headers={"Authorization": f"Bearer {sec_token}"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json() == {"inapp_delivered": True, "telegram_delivered": True}

    r_list = client.get(
        "/notifications",
        headers={"Authorization": f"Bearer {viewer_token}"},
    )
    assert r_list.status_code == 200
    assert r_list.json()["inapp_count"] == 1
    assert len(r_list.json()["telegram_deliveries"]) == 1

"""P2 Optional Notify-Only Telegram Adapter (EXT-009, TG01-TG12)."""

from __future__ import annotations

import html
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.adapters.storage.privacy_sanitizer import Denied, sanitize_for_purpose
from app.core.domain.enums import Role

_TELEGRAM_MAX_LEN = 4096


@dataclass(frozen=True, slots=True)
class TelegramNotifierConfig:
    """Configuration for P2 notify-only Telegram adapter (disabled by default)."""

    enabled: bool = False
    bot_token: str = ""
    chat_allowlist: frozenset[str] = field(default_factory=frozenset)
    api_base_url: str = "https://api.telegram.org"
    max_per_minute: int = 20
    timeout_seconds: float = 5.0


@dataclass(frozen=True, slots=True)
class TelegramDeliveryRecord:
    """Sanitized delivery/refusal audit record."""

    event_id: str
    recipient: str
    dispatch_key: str
    delivered: bool
    reason: str


class TelegramNotificationAdapter:
    """Notify-only Telegram Bot API adapter behind NotificationPort.

    - Never polls getUpdates or accepts commands that alter core state.
    - Fails closed on disabled flag, non-allowlisted chat, missing token, or E05-A DLP denial.
    - Fails open for core operations on Bot API network/HTTP errors.
    """

    def __init__(
        self,
        config: TelegramNotifierConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._transport = transport
        self._seen_keys: set[str] = set()
        self._recent_timestamps: deque[float] = deque()
        self.delivery_log: list[TelegramDeliveryRecord] = []

    def _record(
        self,
        *,
        event_id: str,
        recipient: str,
        dispatch_key: str,
        delivered: bool,
        reason: str,
    ) -> bool:
        self.delivery_log.append(
            TelegramDeliveryRecord(
                event_id=event_id,
                recipient=recipient,
                dispatch_key=dispatch_key,
                delivered=delivered,
                reason=reason,
            )
        )
        return delivered

    def _check_rate_limit(self) -> bool:
        now = time.monotonic()
        while self._recent_timestamps and now - self._recent_timestamps[0] > 60.0:
            self._recent_timestamps.popleft()
        if len(self._recent_timestamps) >= self._config.max_per_minute:
            return False
        self._recent_timestamps.append(now)
        return True

    @staticmethod
    def format_sanitized_html(*, event_id: str, title: str, summary: str) -> str:
        """Render allowlisted, HTML-escaped Telegram message bounded to 4096 chars."""
        safe_event = html.escape(event_id)
        safe_title = html.escape(title)
        safe_summary = html.escape(summary)
        rendered = f"<b>{safe_title}</b>\n<code>{safe_event}</code>\n{safe_summary}"
        if len(rendered) > _TELEGRAM_MAX_LEN:
            return rendered[: _TELEGRAM_MAX_LEN - 3] + "..."
        return rendered

    async def deliver(
        self,
        event_id: str,
        recipient: str,
        message: str,
        *,
        dispatch_key: str,
    ) -> bool:
        if not self._config.enabled:
            return self._record(
                event_id=event_id,
                recipient=recipient,
                dispatch_key=dispatch_key,
                delivered=False,
                reason="TELEGRAM_DISABLED",
            )

        if not self._config.bot_token:
            return self._record(
                event_id=event_id,
                recipient=recipient,
                dispatch_key=dispatch_key,
                delivered=False,
                reason="BOT_TOKEN_MISSING",
            )

        if recipient not in self._config.chat_allowlist:
            return self._record(
                event_id=event_id,
                recipient=recipient,
                dispatch_key=dispatch_key,
                delivered=False,
                reason="RECIPIENT_NOT_ALLOWLISTED",
            )

        if dispatch_key in self._seen_keys:
            return self._record(
                event_id=event_id,
                recipient=recipient,
                dispatch_key=dispatch_key,
                delivered=False,
                reason="DUPLICATE_DISPATCH_KEY",
            )

        dlp = sanitize_for_purpose(
            {"event_id": event_id, "summary": message},
            Role.SECURITY_REVIEWER,
            destination="chat_notification",
            purpose="telegram_notify",
        )
        if isinstance(dlp, Denied):
            return self._record(
                event_id=event_id,
                recipient=recipient,
                dispatch_key=dispatch_key,
                delivered=False,
                reason=f"DLP_DENIED:{dlp.rule_triggered}",
            )

        if not self._check_rate_limit():
            return self._record(
                event_id=event_id,
                recipient=recipient,
                dispatch_key=dispatch_key,
                delivered=False,
                reason="RATE_LIMITED",
            )

        text = self.format_sanitized_html(
            event_id=event_id,
            title="CHA-BAGAN OPS AI Alert",
            summary=str(dlp.data.get("summary", "")),
        )
        url = f"{self._config.api_base_url.rstrip('/')}/bot{self._config.bot_token}/sendMessage"
        payload: dict[str, Any] = {
            "chat_id": recipient,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }

        try:
            async with httpx.AsyncClient(
                transport=self._transport,
                timeout=self._config.timeout_seconds,
            ) as client:
                resp = await client.post(url, json=payload)
                if resp.status_code != 200:
                    return self._record(
                        event_id=event_id,
                        recipient=recipient,
                        dispatch_key=dispatch_key,
                        delivered=False,
                        reason=f"HTTP_{resp.status_code}",
                    )
        except httpx.HTTPError as exc:
            return self._record(
                event_id=event_id,
                recipient=recipient,
                dispatch_key=dispatch_key,
                delivered=False,
                reason=f"NETWORK_ERROR:{type(exc).__name__}",
            )

        self._seen_keys.add(dispatch_key)
        return self._record(
            event_id=event_id,
            recipient=recipient,
            dispatch_key=dispatch_key,
            delivered=True,
            reason="DELIVERED",
        )

"""Combined SpringEdge client providing unified access to SMS and WhatsApp APIs."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .errors import ValidationError
from .sms.client import DEFAULT_SMS_BASE_URL, SmsClient, TransportCallable, resolve_timeout_ms
from .whatsapp.client import DEFAULT_BASE_URL as DEFAULT_WHATSAPP_BASE_URL
from .whatsapp.client import WhatsAppClient

_UNSET: Any = object()


class SpringEdge:
    """Combined SpringEdge SDK client exposing both ``sms`` and ``whatsapp`` sub-clients."""

    def __init__(
        self,
        api_key: str,
        sender: str | None = None,
        phone_number_id: str | None = None,
        waba_id: str | None = None,
        sms_base_url: str | None = DEFAULT_SMS_BASE_URL,
        whatsapp_base_url: str | None = DEFAULT_WHATSAPP_BASE_URL,
        timeout_ms: int | float = 30000,
        max_retries: int = 2,
        transport: TransportCallable | None = None,
        sleep: Callable[[int], None] | None = None,
        user_agent: str | None = None,
        *,
        timeout: float | int | None = None,
    ) -> None:
        """Create a combined SpringEdge client sharing credentials and HTTP settings across SMS and WhatsApp."""
        resolved_timeout_ms = resolve_timeout_ms(timeout_ms, timeout)
        if whatsapp_base_url is not None and not isinstance(whatsapp_base_url, str):
            raise ValidationError("Base URL must start with http:// or https://")

        self.sms = SmsClient(
            api_key,
            sender=sender,
            base_url=sms_base_url,
            timeout_ms=resolved_timeout_ms,
            max_retries=max_retries,
            transport=transport,
            sleep=sleep,
            user_agent=user_agent,
        )
        self.whatsapp = WhatsAppClient(
            api_key,
            phone_number_id=phone_number_id,
            waba_id=waba_id,
            base_url=whatsapp_base_url,
            timeout_ms=resolved_timeout_ms,
            max_retries=max_retries,
            transport=transport,
            sleep=sleep,
            user_agent=user_agent,
        )

        self._api_key = self.sms._api_key
        self._whatsapp_base_url = whatsapp_base_url
        self._timeout_ms = resolved_timeout_ms
        self._max_retries = self.sms._max_retries
        self._transport = transport
        self._sleep = sleep
        self._user_agent = user_agent

    def whatsapp_for(
        self,
        phone_number_id: str | None = None,
        waba_id: str | None = _UNSET,
    ) -> WhatsAppClient:
        """Return a WhatsAppClient for another phone number ID (and optional WABA ID) using the same settings."""
        resolved_waba = self.whatsapp.waba_id if waba_id is _UNSET else waba_id
        return WhatsAppClient(
            self._api_key,
            phone_number_id=phone_number_id,
            waba_id=resolved_waba,
            base_url=self._whatsapp_base_url,
            timeout_ms=self._timeout_ms,
            max_retries=self._max_retries,
            transport=self._transport,
            sleep=self._sleep,
            user_agent=self._user_agent,
        )

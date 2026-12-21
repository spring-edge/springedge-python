"""Shared error types raised by the SpringEdge SMS and WhatsApp clients."""
from __future__ import annotations


class SpringEdgeError(Exception):
    """A request that did not succeed. ``kind``:

    - ``invalid``: stopped here before anything was sent (bad input or settings).
    - ``refused``: SpringEdge or WhatsApp refused it. Nothing was sent or charged.
    - ``retry``: too many calls (HTTP 429). Nothing was sent; try later.
    - ``unknown``: no clear answer (timeout, 409, 5xx). It MAY have been sent: check the status, never resend blindly.
    """

    def __init__(
        self,
        message: str,
        kind: str,
        code: int | None = None,
        http_status: int | None = None,
        details: str | None = None,
        retry_after: int | None = None,
        sms_reason: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.code = code
        self.http_status = http_status
        self.details = details
        self.retry_after = retry_after
        self.sms_reason = sms_reason

    @property
    def can_fall_back_to_sms(self) -> bool:
        """True when the message was certainly not sent, so falling back cannot double up."""
        return self.kind != "unknown"


class ValidationError(SpringEdgeError):
    """Raised when an input or configuration value is invalid before any request is sent."""

    def __init__(self, message: str) -> None:
        super().__init__(message, "invalid", details=message)


class TransportError(Exception):
    """Raised by a transport on network failure or timeout."""

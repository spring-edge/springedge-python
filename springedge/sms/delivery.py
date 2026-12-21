"""Parsing for SpringEdge SMS delivery report HTTP callbacks."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..errors import ValidationError
from .status import describe_status, is_delivered_status, is_final_status


@dataclass(frozen=True)
class DeliveryReport:
    """Parsed callback delivery report received from SpringEdge."""

    message_id: str
    status: str
    recipient: str | None = None
    label: str | None = None

    @property
    def is_final(self) -> bool:
        """True when the status is a known terminal state."""
        return is_final_status(self.status)

    @property
    def is_delivered(self) -> bool:
        """True when the message was delivered."""
        return is_delivered_status(self.status)

    def describe(self) -> str | None:
        """Plain-English description of the delivery status code."""
        return describe_status(self.status)

    def to_dict(self) -> dict[str, Any]:
        """Return a dict using the canonical camelCase field names."""
        return {
            "messageId": self.message_id,
            "status": self.status,
            "recipient": self.recipient,
            "label": self.label,
        }


def _first_param(params: Mapping[str, Any], key: str) -> str | None:
    val = params.get(key)
    raw: str | None = None
    if isinstance(val, str):
        raw = val
    elif isinstance(val, (list, tuple)) or (isinstance(val, Sequence) and not isinstance(val, (bytes, bytearray))):
        if val and isinstance(val[0], str):
            raw = val[0]
    if raw is None or raw.strip() == "":
        return None
    return raw.strip()


def parse_delivery_report(params: Mapping[str, str | list[str]]) -> DeliveryReport:
    """Parse GET query parameters sent by SpringEdge to an SMS delivery report callback URL."""
    if not isinstance(params, Mapping):
        raise ValidationError("Delivery report parameters are missing")
    message_id = _first_param(params, "messageid")
    if message_id is None:
        raise ValidationError("Delivery report messageid is missing")
    status = _first_param(params, "status")
    if status is None:
        raise ValidationError("Delivery report status is missing")
    recipient = _first_param(params, "recipient")
    label = _first_param(params, "label")
    return DeliveryReport(message_id=message_id, status=status, recipient=recipient, label=label)

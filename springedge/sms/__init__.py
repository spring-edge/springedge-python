"""SpringEdge SMS API client and pure helpers. Standard library only."""
from .client import DEFAULT_SMS_BASE_URL, SmsClient, SmsSender, SmsSendResult, SmsStatus, SmsTemplate
from .delivery import DeliveryReport, parse_delivery_report
from .status import (
    AWAITED_DLR,
    DELIVRD,
    DNDNUMB,
    EXPIRED,
    EXPIRED_DLR,
    FAILED,
    INVLD_NUM,
    REJECTD,
    UNDELIV,
    describe_status,
    is_delivered_status,
    is_final_status,
)
from .text import SmsParts, count_parts, fill_template, needs_unicode, sms_error_reason, sms_recipients

__all__ = [
    "DEFAULT_SMS_BASE_URL",
    "SmsClient",
    "SmsSendResult",
    "SmsStatus",
    "SmsSender",
    "SmsTemplate",
    "SmsParts",
    "DeliveryReport",
    "needs_unicode",
    "count_parts",
    "fill_template",
    "sms_recipients",
    "sms_error_reason",
    "is_final_status",
    "is_delivered_status",
    "describe_status",
    "parse_delivery_report",
    "DELIVRD",
    "AWAITED_DLR",
    "EXPIRED_DLR",
    "UNDELIV",
    "FAILED",
    "EXPIRED",
    "REJECTD",
    "DNDNUMB",
    "INVLD_NUM",
]

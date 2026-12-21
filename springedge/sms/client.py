"""SpringEdge SMS API client for sending Indian DLT SMS and checking balances, senders, templates, and status."""
from __future__ import annotations

import json
import math
import re
import time
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from ..errors import SpringEdgeError, ValidationError
from ..whatsapp.client import urllib_transport
from .status import describe_status, is_delivered_status, is_final_status
from .text import count_variables, fill_template, needs_unicode, sms_error_reason, sms_recipients

DEFAULT_SMS_BASE_URL = "https://web.springedge.com/api"

_MAX_GSM_CHARS = 2800
_MAX_UNICODE_CHARS = 1400
_BASE_URL_PATTERN = re.compile(r"\Ahttps?://\S+\Z")
_URL_PATTERN = re.compile(r"\Ahttps?://\S+\Z", re.IGNORECASE)
_LABEL_PATTERN = re.compile(r"\A[A-Za-z0-9_-]{1,100}\Z")
_DECIMAL_PATTERN = re.compile(r"\A-?[0-9]+(?:\.[0-9]+)?\Z")
_INT_PATTERN = re.compile(r"\A-?[0-9]+\Z")
_RETRY_AFTER_PATTERN = re.compile(r"\A[0-9]+\Z")
_WHITESPACE_RUN = re.compile(r"\s+")
_INVALID_JSON = object()

TransportCallable = Callable[[str, str, dict[str, str], bytes | None, int], tuple[int, dict[str, str], bytes]]


@dataclass(frozen=True)
class SmsSendResult:
    """Result of sending an SMS through SpringEdge."""

    group_id: str | None
    message_ids: list[str]
    status: str | None
    recipients: list[str]

    def to_dict(self) -> dict[str, Any]:
        """Return a dict using the canonical camelCase field names."""
        return {
            "groupId": self.group_id,
            "messageIds": list(self.message_ids),
            "status": self.status,
            "recipients": list(self.recipients),
        }


@dataclass(frozen=True)
class SmsStatus:
    """Delivery status of a single SMS message."""

    message_id: str | None
    recipient: str | None
    status: str | None
    updated_at: str | None

    @property
    def is_final(self) -> bool:
        """True when the status is a known terminal state."""
        return is_final_status(self.status)

    @property
    def is_delivered(self) -> bool:
        """True when the message was delivered."""
        return is_delivered_status(self.status)

    def describe(self) -> str | None:
        """Plain-English description of the status code."""
        return describe_status(self.status)

    def to_dict(self) -> dict[str, Any]:
        """Return a dict using the canonical camelCase field names."""
        return {
            "messageId": self.message_id,
            "recipient": self.recipient,
            "status": self.status,
            "updatedAt": self.updated_at,
        }


@dataclass(frozen=True)
class SmsSender:
    """Approved DLT sender ID (header) configured on the SpringEdge account."""

    name: str | None
    type: str | None
    template_count: int | None

    def to_dict(self) -> dict[str, Any]:
        """Return a dict using the canonical camelCase field names."""
        return {
            "name": self.name,
            "type": self.type,
            "templateCount": self.template_count,
        }


@dataclass(frozen=True)
class SmsTemplate:
    """Approved DLT SMS template for a sender ID."""

    text: str
    variables: int

    def fill(self, *values: Any) -> str:
        """Fill each {#var#} placeholder in order with the given values."""
        return fill_template(self.text, list(values))

    def to_dict(self) -> dict[str, Any]:
        """Return a dict using the canonical camelCase field names."""
        return {
            "text": self.text,
            "variables": self.variables,
        }


def resolve_timeout_ms(timeout_ms: int | float = 30000, timeout: float | int | None = None) -> int:
    """Validate timeout_ms (or optional timeout in seconds) and return milliseconds."""
    if timeout is not None:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValidationError("timeout must be positive")
        ms = int(round(timeout * 1000))
        if ms <= 0:
            raise ValidationError("timeout must be positive")
        return ms
    if (
        isinstance(timeout_ms, bool)
        or not isinstance(timeout_ms, (int, float))
        or not math.isfinite(timeout_ms)
        or int(timeout_ms) <= 0
    ):
        raise ValidationError("timeout_ms must be positive")
    return int(timeout_ms)


def _str_val(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        return json.dumps(value)
    return None


def _non_blank_str(value: Any) -> str | None:
    text = _str_val(value)
    if text is None or text.strip() == "":
        return None
    return text.strip()


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return int(value)
    if isinstance(value, str) and _INT_PATTERN.match(value.strip()):
        return int(value.strip())
    return None


def _retry_after(headers: dict[str, str]) -> int | None:
    val = headers.get("retry-after")
    if isinstance(val, str) and _RETRY_AFTER_PATTERN.match(val.strip()):
        return int(val.strip())
    return None


def _parse_message_ids(raw: Any) -> list[str]:
    out: list[str] = []
    if isinstance(raw, str):
        for part in raw.split(","):
            cleaned = part.strip()
            if cleaned:
                out.append(cleaned)
    elif isinstance(raw, list):
        for item in raw:
            cleaned = _non_blank_str(item)
            if cleaned is not None:
                out.append(cleaned)
    return out


def _parse_status_row(row: dict[str, Any], fallback_message_id: str | None) -> SmsStatus:
    mid = _non_blank_str(row.get("id"))
    if mid is None:
        mid = fallback_message_id
    return SmsStatus(
        message_id=mid,
        recipient=_non_blank_str(row.get("Recipient")),
        status=_non_blank_str(row.get("status")),
        updated_at=_non_blank_str(row.get("UpdatedTime")),
    )


class SmsClient:
    """Client for sending Indian DLT SMS and querying balances, senders, templates, and delivery status."""

    def __init__(
        self,
        api_key: str,
        sender: str | None = None,
        base_url: str | None = DEFAULT_SMS_BASE_URL,
        timeout_ms: int | float = 30000,
        max_retries: int = 2,
        transport: TransportCallable | None = None,
        sleep: Callable[[int], None] | None = None,
        user_agent: str | None = None,
        *,
        timeout: float | int | None = None,
    ) -> None:
        """Create an SMS client.

        ``max_retries`` retries only on HTTP 429. ``transport`` follows the same
        ``(method, url, headers, body, timeout_ms) -> (status, headers, body_bytes)`` convention as ``WhatsAppClient``.
        """
        if not isinstance(api_key, str) or api_key.strip() == "":
            raise ValidationError("API key is missing")
        self._api_key = api_key.strip()

        if sender is None:
            self.sender: str | None = None
        elif not isinstance(sender, str):
            raise ValidationError("Sender ID must be text")
        else:
            self.sender = sender.strip() or None

        if base_url is None:
            raw_url = DEFAULT_SMS_BASE_URL
        elif not isinstance(base_url, str):
            raise ValidationError("Base URL must start with http:// or https://")
        else:
            raw_url = base_url.rstrip("/")
        if not _BASE_URL_PATTERN.match(raw_url):
            raise ValidationError("Base URL must start with http:// or https://")
        self._base_url = raw_url

        self._timeout_ms = resolve_timeout_ms(timeout_ms, timeout)

        if max_retries is None or isinstance(max_retries, bool) or not isinstance(max_retries, int):
            raise ValidationError("max_retries must be an integer")
        self._max_retries = max(0, max_retries)

        self._transport: TransportCallable = transport or urllib_transport
        self._sleep: Callable[[int], None] = sleep or (lambda ms: time.sleep(ms / 1000.0))

        if user_agent is None:
            self._user_agent: str | None = None
        elif not isinstance(user_agent, str):
            raise ValidationError("user_agent must be text")
        else:
            self._user_agent = user_agent.strip() or None

    def send(
        self,
        to: str | Sequence[str],
        message: str,
        sender: str | None = None,
        unicode: bool | None = None,
        callback_url: str | None = None,
        label: str | None = None,
    ) -> SmsSendResult:
        """Send an SMS to one or more Indian mobile numbers."""
        recipients = sms_recipients(to)

        raw_sender = sender if sender is not None else self.sender
        if raw_sender is not None and not isinstance(raw_sender, str):
            raise ValidationError("Sender ID must be text")
        if raw_sender is None or raw_sender.strip() == "":
            raise ValidationError("Sender ID is missing")
        clean_sender = raw_sender.strip()

        if not isinstance(message, str):
            raise ValidationError("Message must be text")
        if message.strip() == "":
            raise ValidationError("Message is empty")

        if unicode is not None and not isinstance(unicode, bool):
            raise ValidationError("unicode must be a boolean or None")
        needs_uni = needs_unicode(message)
        if unicode is False and needs_uni:
            raise ValidationError("Message contains non-GSM characters and requires Unicode")
        use_unicode = unicode if unicode is not None else needs_uni
        max_len = _MAX_UNICODE_CHARS if use_unicode else _MAX_GSM_CHARS
        if len(message) > max_len:
            raise ValidationError("Message is longer than %d characters" % max_len)

        if callback_url is not None and (not isinstance(callback_url, str) or not _URL_PATTERN.match(callback_url)):
            raise ValidationError("Callback URL must start with http:// or https://")
        if label is not None and (not isinstance(label, str) or not _LABEL_PATTERN.match(label)):
            raise ValidationError("Label must be 1 to 100 letters, digits, underscores, or hyphens")
        if callback_url is not None and label is None:
            raise ValidationError("A label is required when callbackUrl is given")

        fields: dict[str, str] = {
            "sender": clean_sender,
            "to": ",".join(recipients),
            "message": message,
        }
        if use_unicode:
            fields["unicode"] = "1"
        if callback_url is not None:
            fields["callbackurl"] = callback_url
        if label is not None:
            fields["label"] = label

        status, body_text, data = self._request_checked("web/send", fields, is_send=True)
        if not isinstance(data, dict):
            raise self._unexpected_reply(True, status, body_text)
        group_id = _non_blank_str(data.get("groupID"))
        message_ids = _parse_message_ids(data.get("MessageIDs"))
        if group_id is None and not message_ids:
            raise self._unexpected_reply(True, status, body_text)
        msg_status = _non_blank_str(data.get("status"))
        return SmsSendResult(
            group_id=group_id,
            message_ids=message_ids,
            status=msg_status,
            recipients=recipients,
        )

    def get_status(self, message_id: str) -> SmsStatus:
        """Check delivery status for a single SMS message ID."""
        if not isinstance(message_id, str) or message_id.strip() == "":
            raise ValidationError("Message ID is missing")
        clean_id = message_id.strip()
        status, body_text, data = self._request_checked("status/message", {"messageid": clean_id}, is_send=False)
        if not isinstance(data, dict):
            raise self._unexpected_reply(False, status, body_text)
        return _parse_status_row(data, clean_id)

    def get_group_status(self, group_id: str | int) -> list[SmsStatus]:
        """Check delivery status for all messages in a batch group ID."""
        if isinstance(group_id, int) and not isinstance(group_id, bool):
            clean_gid = str(group_id)
        elif isinstance(group_id, str) and group_id.strip() != "":
            clean_gid = group_id.strip()
        else:
            raise ValidationError("Group ID is missing")

        status, body_text, data = self._request_checked("status/group", {"messagegid": clean_gid}, is_send=False)
        if isinstance(data, list):
            out: list[SmsStatus] = []
            for item in data:
                if not isinstance(item, dict):
                    raise self._unexpected_reply(False, status, body_text)
                out.append(_parse_status_row(item, None))
            return out
        if isinstance(data, dict) and _non_blank_str(data.get("id")) is not None:
            return [_parse_status_row(data, None)]
        raise self._unexpected_reply(False, status, body_text)

    def get_balance(self) -> float | int:
        """Return the remaining SMS credit balance on the SpringEdge account."""
        status, body_text, data = self._request_checked("status/credit", {}, is_send=False)
        if not isinstance(data, dict):
            raise self._unexpected_reply(False, status, body_text)
        raw = data.get("credits")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
            return raw
        if isinstance(raw, str):
            text = raw.strip()
            if _DECIMAL_PATTERN.match(text):
                if "." in text:
                    val = float(text)
                    if math.isfinite(val):
                        return val
                else:
                    return int(text)
        raise self._unexpected_reply(False, status, body_text)

    def list_senders(self) -> list[SmsSender]:
        """List approved DLT sender IDs (headers) on the SpringEdge account."""
        status, body_text, data = self._request_checked("web/get_headers", {}, is_send=False)
        if not isinstance(data, dict) or not isinstance(data.get("headers"), list):
            raise self._unexpected_reply(False, status, body_text)
        out: list[SmsSender] = []
        for item in data["headers"]:
            if not isinstance(item, dict):
                raise self._unexpected_reply(False, status, body_text)
            name = _str_val(item.get("header_name"))
            sender_type = _str_val(item.get("type"))
            template_count = _to_int(item.get("templates"))
            out.append(SmsSender(name=name, type=sender_type, template_count=template_count))
        return out

    def list_templates(self, sender: str | None = None) -> list[SmsTemplate]:
        """List approved DLT templates for the given sender ID (or the default sender if omitted)."""
        raw_sender = sender if sender is not None else self.sender
        if raw_sender is not None and not isinstance(raw_sender, str):
            raise ValidationError("Sender ID must be text")
        if raw_sender is None or raw_sender.strip() == "":
            raise ValidationError("Sender ID is missing")
        clean_sender = raw_sender.strip()

        status, body_text, data = self._request_checked("web/get_templates", {"sender": clean_sender}, is_send=False)
        if not isinstance(data, dict) or not isinstance(data.get("templates"), list):
            raise self._unexpected_reply(False, status, body_text)
        out: list[SmsTemplate] = []
        for item in data["templates"]:
            if not isinstance(item, dict):
                raise self._unexpected_reply(False, status, body_text)
            text = _str_val(item.get("template_text"))
            if text is None:
                raise self._unexpected_reply(False, status, body_text)
            out.append(SmsTemplate(text=text, variables=count_variables(text)))
        return out

    def _request_checked(self, endpoint: str, fields: dict[str, str], *, is_send: bool) -> tuple[int, str, Any]:
        status, headers, raw = self._post(endpoint, fields, is_send=is_send)
        body_text = raw.decode("utf-8", errors="replace")

        if status == 429:
            raise SpringEdgeError(
                "Too many requests (HTTP 429): try again later",
                "retry",
                http_status=status,
                details=self._clip_details(body_text),
                retry_after=_retry_after(headers),
            )
        if status >= 500:
            msg = (
                "SpringEdge server error (HTTP %d): the SMS may or may not have been sent" % status
                if is_send
                else "SpringEdge server error (HTTP %d)" % status
            )
            raise SpringEdgeError(
                msg,
                "unknown",
                http_status=status,
                details=self._clip_details(body_text),
            )

        try:
            parsed: Any = json.loads(body_text)
        except ValueError:
            parsed = _INVALID_JSON

        is_2xx = 200 <= status < 300
        raw_error: str | None = None
        if isinstance(parsed, dict):
            err_val = parsed.get("error")
            if isinstance(err_val, str) and err_val.strip() != "":
                raw_error = err_val
        elif isinstance(parsed, str) and parsed.strip() != "":
            raw_error = parsed
        elif parsed is _INVALID_JSON and not is_2xx and body_text.strip() != "":
            raw_error = body_text

        if raw_error is not None:
            cleaned = self._clean_error_text(raw_error)
            reason = sms_error_reason(cleaned)
            raise SpringEdgeError(
                cleaned,
                "refused",
                http_status=status,
                details=cleaned,
                sms_reason=reason,
            )

        if not is_2xx:
            msg = "HTTP %d" % status
            raise SpringEdgeError(
                msg,
                "refused",
                http_status=status,
                details=msg,
            )

        return status, body_text, parsed

    def _post(self, endpoint: str, fields: dict[str, str], *, is_send: bool) -> tuple[int, dict[str, str], bytes]:
        form: dict[str, str] = {"apikey": self._api_key}
        form.update(fields)
        form["format"] = "json"
        body_bytes = urllib.parse.urlencode(form, encoding="utf-8").encode("utf-8")

        headers: dict[str, str] = {
            "content-type": "application/x-www-form-urlencoded; charset=utf-8",
            "accept": "application/json",
        }
        if self._user_agent is not None:
            headers["user-agent"] = self._user_agent

        url = self._base_url + "/" + endpoint
        attempt = 0
        while True:
            try:
                status, rh, raw = self._transport("POST", url, dict(headers), body_bytes, self._timeout_ms)
            except Exception as e:  # noqa: BLE001 - any transport failure means no clear answer
                reason = self._redact(str(e))
                if not reason or reason.strip() == "":
                    reason = "network error"
                msg = (
                    "No answer from SpringEdge (%s): the SMS may or may not have been sent" % reason
                    if is_send
                    else "No answer from SpringEdge (%s)" % reason
                )
                raise SpringEdgeError(msg, "unknown", details=reason) from e

            norm_headers = {str(k).lower(): v for k, v in (rh or {}).items()}
            raw_bytes = bytes(raw) if isinstance(raw, (bytes, bytearray)) else str(raw or "").encode("utf-8")
            if status == 429 and attempt < self._max_retries:
                wait = min(60, max(1, _retry_after(norm_headers) or 1))
                self._sleep(wait * 1000)
                attempt += 1
                continue
            return status, norm_headers, raw_bytes

    def _unexpected_reply(self, is_send: bool, status: int, body_text: str) -> SpringEdgeError:
        msg = (
            "Unexpected reply from SpringEdge: the SMS may or may not have been sent"
            if is_send
            else "Unexpected reply from SpringEdge"
        )
        return SpringEdgeError(
            msg,
            "unknown",
            http_status=status,
            details=self._clip_details(body_text),
        )

    def _clean_error_text(self, raw: str) -> str:
        text = _WHITESPACE_RUN.sub(" ", self._redact(raw)).strip()
        return text[:500]

    def _clip_details(self, raw: str | None) -> str | None:
        if raw is None:
            return None
        text = self._redact(raw).strip()
        if not text:
            return None
        return text[:500]

    def _redact(self, text: str) -> str:
        key = self._api_key
        out = text.replace(key, "***")
        for encoded in (urllib.parse.quote_plus(key), urllib.parse.quote(key, safe="")):
            if encoded and encoded != key:
                out = out.replace(encoded, "***")
        return out

"""Local SMS helpers for GSM/Unicode inspection, part counting, templates, recipients, and error classification."""
from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..errors import ValidationError
from ..phone import normalize_indian_mobile

_GSM_BASIC = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_GSM_EXT = frozenset("\f^{}\\[~]|€")
_PLACEHOLDER = "{#var#}"
_MAX_TEMPLATE_VAR_CHARS = 30
_RECIPIENT_SPLIT = re.compile(r"[,;\r\n]+")
_WHITESPACE_RUN = re.compile(r"\s+")

_ACCOUNT_ERRORS = (
    "invalid api key",
    "invalid credentials or inactive account",
    "insufficent funds",
    "insufficient funds",
    "insufficient credits",
    "invalid sender id",
)


@dataclass(frozen=True)
class SmsParts:
    """Character encoding and SMS segment count for a message."""

    unicode: bool
    characters: int
    parts: int

    def to_dict(self) -> dict[str, Any]:
        """Return a dict using the canonical camelCase field names."""
        return {
            "unicode": self.unicode,
            "characters": self.characters,
            "parts": self.parts,
        }


def needs_unicode(text: str) -> bool:
    """Return True if the message contains any character outside the GSM 03.38 basic and extension sets."""
    if not isinstance(text, str):
        raise ValidationError("Message must be text")
    for ch in text:
        if ch not in _GSM_BASIC and ch not in _GSM_EXT:
            return True
    return False


def count_parts(text: str) -> SmsParts:
    """Count characters (GSM septets or UTF-16 code units) and SMS segments for the given text."""
    if not isinstance(text, str):
        raise ValidationError("Message must be text")
    septets = 0
    unicode = False
    for ch in text:
        if ch in _GSM_EXT:
            septets += 2
        elif ch in _GSM_BASIC:
            septets += 1
        else:
            unicode = True
            break
    if unicode:
        chars = sum(2 if ord(ch) > 0xFFFF else 1 for ch in text)
        parts = 0 if chars == 0 else (1 if chars <= 70 else (chars + 66) // 67)
        return SmsParts(unicode=True, characters=chars, parts=parts)
    parts = 0 if septets == 0 else (1 if septets <= 160 else (septets + 152) // 153)
    return SmsParts(unicode=False, characters=septets, parts=parts)


def count_variables(template: str) -> int:
    """Count the number of {#var#} placeholders in a template string."""
    return template.count(_PLACEHOLDER)


def _value_to_str(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        return json.dumps(value)
    return None


def _has_line_break(text: str) -> bool:
    for ch in text:
        if ch in ("\n", "\r", "\u0085", "\u2028", "\u2029"):
            return True
    return False


def fill_template(template: str, values: Sequence[Any]) -> str:
    """Replace each {#var#} placeholder in order, checking the DLT 30-character variable limit."""
    if not isinstance(template, str):
        raise ValidationError("Template text is missing")
    if values is None:
        raise ValidationError("Template values are missing")
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise ValidationError("Template values must be a list or tuple")

    count = count_variables(template)
    problems: list[str] = []
    if len(values) != count:
        problems.append("expected %d value(s), got %d" % (count, len(values)))

    cleaned: list[str] = []
    for idx, val in enumerate(values, start=1):
        text = _value_to_str(val)
        if text is None:
            problems.append("value %d must be text or a number" % idx)
        elif text.strip() == "":
            problems.append("value %d is empty" % idx)
        elif _has_line_break(text):
            problems.append("value %d contains a line break" % idx)
        elif len(text) > _MAX_TEMPLATE_VAR_CHARS:
            problems.append("value %d is longer than %d characters" % (idx, _MAX_TEMPLATE_VAR_CHARS))
        else:
            cleaned.append(text)

    if problems:
        raise ValidationError("Invalid template values: " + "; ".join(problems))
    if count == 0:
        return template

    chunks = template.split(_PLACEHOLDER)
    out = [chunks[0]]
    for i, replacement in enumerate(cleaned):
        out.append(replacement)
        out.append(chunks[i + 1])
    return "".join(out)


def sms_recipients(to: str | Sequence[str]) -> list[str]:
    """Split and normalize Indian mobile numbers, ignoring blanks and deduplicating while keeping order."""
    if isinstance(to, str):
        items: Sequence[Any] = _RECIPIENT_SPLIT.split(to)
    elif isinstance(to, (list, tuple)):
        items = to
    else:
        raise ValidationError("Phone number is missing")

    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if isinstance(item, str) and item.strip() == "":
            continue
        cleaned = normalize_indian_mobile(item)
        if cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)

    if not out:
        raise ValidationError("At least one recipient phone number is required")
    return out


def _matches_prefix(normalized: str, prefix: str) -> bool:
    if normalized == prefix:
        return True
    if len(normalized) > len(prefix) and normalized.startswith(prefix):
        nxt = normalized[len(prefix)]
        return nxt == " " or nxt == ":"
    return False


def sms_error_reason(text: str | None) -> str | None:
    """Classify a SpringEdge SMS API error message into 'account', 'promo_hours', or 'message'."""
    if text is None or not isinstance(text, str):
        return None
    norm = _WHITESPACE_RUN.sub(" ", text).strip().rstrip(".").lower()
    for prefix in _ACCOUNT_ERRORS:
        if _matches_prefix(norm, prefix):
            return "account"
    if _matches_prefix(norm, "promo time exceeded"):
        return "promo_hours"
    return "message"

import re

from .errors import ValidationError
from .util import num_str


def _fnv1a32(text):
    h = 0x811C9DC5
    for b in text.encode("utf-8"):
        h ^= b
        h = (h * 0x01000193) & 0xFFFFFFFF
    return "%08x" % h


def idempotency_key(*parts):
    """Builds an Idempotency-Key from parts: idempotency_key("woo", 1042, "completed") -> "woo-1042-completed".
    Characters outside A-Z a-z 0-9 . _ : - become "_". Keys over 100 characters are shortened with a hash."""
    clean = [re.sub(r"[^A-Za-z0-9._:-]", "_", p if isinstance(p, str) else num_str(p)) for p in parts]
    if not clean or any(p == "" for p in clean):
        raise ValidationError("Idempotency key needs at least one non-empty part")
    joined = "-".join(clean)
    if len(joined) <= 100:
        return joined
    return joined[:91] + "-" + _fnv1a32(joined)

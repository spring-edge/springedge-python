"""Known SpringEdge SMS delivery status codes and plain-English descriptions."""
from __future__ import annotations

DELIVRD = "DELIVRD"
AWAITED_DLR = "AWAITED-DLR"
EXPIRED_DLR = "EXPIRED-DLR"
UNDELIV = "UNDELIV"
FAILED = "FAILED"
EXPIRED = "EXPIRED"
REJECTD = "REJECTD"
DNDNUMB = "DNDNUMB"
INVLD_NUM = "INVLD-NUM"

_KNOWN: dict[str, tuple[bool, bool, str]] = {
    DELIVRD: (True, True, "Delivered"),
    AWAITED_DLR: (False, False, "Sent, waiting for the delivery report"),
    EXPIRED_DLR: (True, False, "No delivery report received"),
    UNDELIV: (True, False, "Not delivered (phone off or out of reach)"),
    FAILED: (True, False, "Failed"),
    EXPIRED: (True, False, "Expired before delivery"),
    REJECTD: (True, False, "Rejected by the operator (often a template or sender ID mismatch)"),
    DNDNUMB: (True, False, "Blocked: the number is on DND"),
    INVLD_NUM: (True, False, "Invalid number"),
}


def _lookup(status: str | None) -> tuple[bool, bool, str] | None:
    if not isinstance(status, str):
        return None
    return _KNOWN.get(status.strip().upper())


def is_final_status(status: str | None) -> bool:
    """Return True when the status is a known terminal state (everything known except AWAITED-DLR)."""
    info = _lookup(status)
    return info is not None and info[0]


def is_delivered_status(status: str | None) -> bool:
    """Return True when the status indicates successful delivery (DELIVRD)."""
    info = _lookup(status)
    return info is not None and info[1]


def describe_status(status: str | None) -> str | None:
    """Return a plain-English description for known codes, or the input status as given if unknown or None."""
    if status is None:
        return None
    info = _lookup(status)
    return info[2] if info is not None else status

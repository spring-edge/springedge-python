"""Errors raised by the WhatsApp client (re-exported from springedge.errors)."""
from ..errors import SpringEdgeError, TransportError, ValidationError

SpringEdgeWhatsAppError = SpringEdgeError

__all__ = ["SpringEdgeError", "SpringEdgeWhatsAppError", "ValidationError", "TransportError"]

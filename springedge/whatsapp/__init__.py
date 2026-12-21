"""SpringEdge WhatsApp API client: send templates, text, files and buttons, check status,
verify and parse webhooks. Standard library only."""
from .client import (
    DEFAULT_BASE_URL, MAX_UPLOAD_BYTES, MEDIA_TYPES, UPLOAD_MIME_TYPES, VERSION, WhatsAppClient, urllib_transport,
)
from .errors import SpringEdgeWhatsAppError, TransportError, ValidationError
from .idempotency import idempotency_key
from .phone import normalize_phone
from .templates import build_template_components, template_requirements
from .webhook import event_key, handle_webhook, parse_webhook, should_apply_status, verify_signature

__version__ = VERSION
__all__ = [
    "WhatsAppClient", "urllib_transport", "VERSION", "DEFAULT_BASE_URL", "MAX_UPLOAD_BYTES", "MEDIA_TYPES",
    "UPLOAD_MIME_TYPES", "SpringEdgeWhatsAppError", "ValidationError", "TransportError", "idempotency_key",
    "normalize_phone", "template_requirements", "build_template_components", "verify_signature", "parse_webhook",
    "handle_webhook", "should_apply_status", "event_key",
]

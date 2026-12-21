import hashlib
import hmac
import json
import re

from .errors import ValidationError
from .util import is_number, lst, obj, s, to_int

MEDIA_TYPES = ("image", "video", "audio", "document", "sticker")
_RANK = {"accepted": 0, "sent": 1, "delivered": 2, "read": 3, "failed": 4}


def verify_signature(raw_body, signature_header, secret):
    """Checks the X-Hub-Signature-256 header against the raw request body (exactly as received, before parsing)."""
    if not isinstance(secret, str) or secret == "" or not isinstance(signature_header, str):
        return False
    if isinstance(raw_body, str):
        raw_body = raw_body.encode("utf-8")
    if not isinstance(raw_body, (bytes, bytearray)):
        return False
    header = signature_header.strip()
    if header[:7].lower() != "sha256=":
        return False
    given = header[7:].lower()
    if not re.fullmatch(r"[0-9a-f]{64}", given):
        return False
    expected = hmac.new(secret.encode("utf-8"), bytes(raw_body), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, given)


def normalize_errors(value):
    out = []
    for e in lst(value):
        if isinstance(e, dict):
            out.append({"code": to_int(e.get("code")), "title": s(e.get("title")), "message": s(e.get("message")),
                        "details": s(obj(e.get("error_data")).get("details"))})
    return out


def _num(v):
    return v if is_number(v) else None


def parse_webhook(raw):
    """Turns a webhook body (raw JSON text/bytes or a decoded dict) into a flat list of event dicts.
    Each has kind "status" or "message"; "raw" holds the original part."""
    payload = raw
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw).decode("utf-8", errors="replace")
    if isinstance(raw, str):
        try:
            payload = json.loads(raw)
        except ValueError:
            raise ValidationError("Webhook body is not valid JSON")
    if not isinstance(payload, dict):
        raise ValidationError("Webhook body is not a JSON object")
    events = []
    if payload.get("object") != "whatsapp_business_account" or not isinstance(payload.get("entry"), list):
        return events
    for entry in payload["entry"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("changes"), list):
            continue
        waba_id = s(entry.get("id"))
        for change in entry["changes"]:
            if not isinstance(change, dict) or change.get("field") != "messages" or not isinstance(change.get("value"), dict):
                continue
            value = change["value"]
            meta = obj(value.get("metadata"))
            base = {"phone_number_id": s(meta.get("phone_number_id")), "waba_id": waba_id,
                    "display_phone_number": s(meta.get("display_phone_number"))}
            for st in lst(value.get("statuses")):
                if not isinstance(st, dict):
                    continue
                pricing = obj(st.get("pricing"))
                ev = {"kind": "status", "message_id": s(st.get("id")), "status": s(st.get("status")),
                      "timestamp": to_int(st.get("timestamp")), "recipient": s(st.get("recipient_id")),
                      "reference": s(st.get("biz_opaque_callback_data")), "category": s(pricing.get("category")),
                      "billable": pricing["billable"] if isinstance(pricing.get("billable"), bool) else None,
                      "errors": normalize_errors(st.get("errors"))}
                ev.update(base)
                ev["raw"] = st
                events.append(ev)
            contacts = [c for c in lst(value.get("contacts")) if isinstance(c, dict)]
            for m in lst(value.get("messages")):
                if not isinstance(m, dict):
                    continue
                mtype = s(m.get("type"))
                sender = s(m.get("from"))
                name = None
                for c in contacts:
                    if s(c.get("wa_id")) == sender:
                        name = s(obj(c.get("profile")).get("name"))
                        break
                ev = {"kind": "message", "message_id": s(m.get("id")), "from": sender, "name": name,
                      "timestamp": to_int(m.get("timestamp")), "type": mtype, "text": None, "button": None,
                      "media": None, "location": None, "reaction": None,
                      "context_message_id": s(obj(m.get("context")).get("id"))}
                if mtype == "text":
                    ev["text"] = s(obj(m.get("text")).get("body"))
                elif mtype in MEDIA_TYPES:
                    md = obj(m.get(mtype))
                    ev["media"] = {"id": s(md.get("id")), "mime_type": s(md.get("mime_type")), "sha256": s(md.get("sha256")),
                                   "caption": s(md.get("caption")), "filename": s(md.get("filename"))}
                elif mtype == "button":
                    b = obj(m.get("button"))
                    payload_ = s(b.get("payload"))
                    text = s(b.get("text"))
                    ev["button"] = {"id": payload_ if payload_ is not None else text, "title": text if text is not None else payload_}
                elif mtype == "interactive":
                    it = obj(m.get("interactive"))
                    reply = it.get("button_reply") if isinstance(it.get("button_reply"), dict) else (
                        it.get("list_reply") if isinstance(it.get("list_reply"), dict) else None)
                    if reply is not None:
                        ev["button"] = {"id": s(reply.get("id")), "title": s(reply.get("title"))}
                elif mtype == "location":
                    loc = obj(m.get("location"))
                    ev["location"] = {"latitude": _num(loc.get("latitude")), "longitude": _num(loc.get("longitude")),
                                      "name": s(loc.get("name")), "address": s(loc.get("address"))}
                elif mtype == "reaction":
                    r = obj(m.get("reaction"))
                    ev["reaction"] = {"message_id": s(r.get("message_id")), "emoji": s(r.get("emoji"))}
                ev.update(base)
                ev["raw"] = m
                events.append(ev)
    return events


def handle_webhook(raw_body, signature_header, secret):
    """Verifies the signature, then parses. Raises ValidationError when the signature is wrong."""
    if not verify_signature(raw_body, signature_header, secret):
        raise ValidationError("Webhook signature does not match")
    return parse_webhook(raw_body)


def should_apply_status(current, incoming):
    """Status updates can arrive twice or out of order: apply one only if it moves the message forward."""
    if not isinstance(incoming, str) or incoming.lower() not in _RANK:
        return False
    cur = _RANK.get(current.lower(), 0) if isinstance(current, str) else 0
    return _RANK[incoming.lower()] > cur


def event_key(event):
    """"<message id>:<status>" for statuses, the message id for messages."""
    if event.get("kind") == "status":
        return "%s:%s" % (event.get("message_id"), event.get("status"))
    return str(event.get("message_id"))

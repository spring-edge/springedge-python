"""SpringEdge WhatsApp API client. Same behaviour as the TypeScript and PHP versions.

    wa = WhatsAppClient(api_key="...", phone_number_id="...", waba_id="...")
    r = wa.send_template("9876543210", "order_update", "en", components, idempotency_key="order-1042-shipped")
"""
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from .errors import SpringEdgeWhatsAppError, TransportError, ValidationError
from .phone import normalize_phone
from .templates import build_template_components
from .util import is_blank, is_number, require_text, s, to_int
from .webhook import normalize_errors

VERSION = "0.1.0"
DEFAULT_BASE_URL = "https://web.springedge.com/api/whatsapp/v1"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MEDIA_TYPES = ("image", "document", "video", "audio", "sticker")
UPLOAD_MIME_TYPES = (
    "image/jpeg", "image/png", "application/pdf", "text/plain",
    "application/msword", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-powerpoint", "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "video/mp4", "video/3gpp", "audio/mpeg", "audio/mp4", "audio/aac", "audio/amr", "audio/ogg",
)
TEMPLATE_STATUSES = ("APPROVED", "PENDING", "REJECTED", "PAUSED")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def urllib_transport(method, url, headers, body, timeout_ms):
    """Default transport (standard library only). Returns (status, headers_lowercase, body_bytes)."""
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with _opener.open(req, timeout=timeout_ms / 1000.0) as res:
            return res.status, {k.lower(): v for k, v in res.headers.items()}, res.read()
    except urllib.error.HTTPError as e:
        try:
            data = e.read()
        except Exception:  # noqa: BLE001
            data = b""
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, data
    except (urllib.error.URLError, socket.timeout, OSError, ValueError) as e:
        raise TransportError(str(getattr(e, "reason", e)))


def _enc(segment):
    return urllib.parse.quote(segment, safe="")


def _json(body):
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, AttributeError):
        return None


def _retry_after(headers):
    v = headers.get("retry-after")
    if isinstance(v, str) and re.fullmatch(r"[0-9]+", v.strip()):
        return int(v.strip())
    return None


def _error_from_response(status, headers, body):
    data = _json(body)
    code = None
    message = "HTTP %d" % status
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        e = data["error"]
        code = to_int(e.get("code"))
        message = s(e.get("message")) or message
        ed = e.get("error_data") if isinstance(e.get("error_data"), dict) else {}
        details = s(ed.get("details"))
        if details is None:
            details = s(e.get("message"))
    else:
        text = body.decode("utf-8", errors="replace").strip()
        details = text[:500] if text else None
    if status == 429:
        kind = "retry"
    elif status == 409 or status >= 500 or code == 131000:
        kind = "unknown"
    elif status >= 400:
        kind = "refused"
    else:
        kind = "unknown"
    return SpringEdgeWhatsAppError(details if details is not None else message, kind, code=code, http_status=status,
                                   details=details, retry_after=_retry_after(headers))


def _optional_text(v, field, maximum):
    if v is None:
        return None
    return require_text(v, field, maximum)


class WhatsAppClient:
    def __init__(self, api_key, phone_number_id=None, waba_id=None, base_url=DEFAULT_BASE_URL, timeout_ms=30000,
                 max_retries=2, transport=None, sleep=None, user_agent=None):
        """max_retries: automatic retries after HTTP 429 only. Nothing else is ever retried automatically.
        transport: callable(method, url, headers, body_bytes_or_None, timeout_ms) -> (status, headers, body_bytes)."""
        if not isinstance(api_key, str) or api_key.strip() == "":
            raise ValidationError("API key is missing")
        self._api_key = api_key.strip()
        self.phone_number_id = str(phone_number_id).strip() or None if phone_number_id is not None else None
        self.waba_id = str(waba_id).strip() or None if waba_id is not None else None
        self._base_url = (base_url if base_url is not None else DEFAULT_BASE_URL).rstrip("/")
        if not re.fullmatch(r"https?://\S+", self._base_url):
            raise ValidationError("Base URL must start with https://")
        self._timeout_ms = int(timeout_ms)
        self._max_retries = max(0, int(max_retries))
        self._transport = transport or urllib_transport
        self._sleep = sleep or (lambda ms: time.sleep(ms / 1000.0))
        self._user_agent = user_agent or ("springedge-whatsapp-python/" + VERSION)

    # ------------------------------------------------------------------ sending

    def send(self, payload, idempotency_key=None, reference=None, reply_to=None):
        """Sends any message payload in Meta's format. messaging_product is added and "to" is cleaned."""
        pnid = self._need_phone_number_id()
        if not isinstance(payload, dict):
            raise ValidationError("Message must be a dict")
        body = dict(payload)
        body["messaging_product"] = "whatsapp"
        body["to"] = normalize_phone(payload.get("to"))
        idem = self._apply_options(body, idempotency_key, reference, reply_to)
        status, _, raw = self._request("POST", "/%s/messages" % _enc(pnid), json_body=body, idempotency_key=idem)
        data = _json(raw)
        msgs = data.get("messages") if isinstance(data, dict) else None
        msg = msgs[0] if isinstance(msgs, list) and msgs and isinstance(msgs[0], dict) else None
        mid = s(msg.get("id")) if msg else None
        if not msg or not mid:
            raise SpringEdgeWhatsAppError("The reply had no message ID: the message may or may not have been sent",
                                          "unknown", http_status=status)
        contacts = data.get("contacts")
        contact = contacts[0] if isinstance(contacts, list) and contacts and isinstance(contacts[0], dict) else {}
        return {"message_id": mid, "wa_id": s(contact.get("wa_id")), "input": s(contact.get("input")),
                "message_status": s(msg.get("message_status"))}

    def send_template(self, to, name, language, components=None, **options):
        require_text(name, "Template name", 512)
        require_text(language, "Template language", 20)
        components = list(components or [])
        template = {"name": name.strip(), "language": {"code": language.strip()}}
        if components:
            template["components"] = components
        return self.send({"to": to, "type": "template", "template": template}, **options)

    def send_template_with_values(self, to, template, values, **options):
        """Builds the components from plain values (see build_template_components) and sends."""
        if isinstance(template, dict) and template.get("status") is not None and str(template["status"]).upper() != "APPROVED":
            raise ValidationError('Template "%s" is %s, not APPROVED' % (template.get("name"), template["status"]))
        normalize_phone(to)
        components = build_template_components(template, values)
        return self.send_template(to, str(template["name"]), str(template.get("language") or ""), components, **options)

    def send_text(self, to, body, preview_url=None, **options):
        """Free text. Only within 24 hours of the customer's last message."""
        require_text(body, "Text", 4096)
        text = {"body": body}
        if preview_url is not None:
            text["preview_url"] = bool(preview_url)
        return self.send({"to": to, "type": "text", "text": text}, **options)

    def send_media(self, to, type, media, **options):  # noqa: A002 - mirrors the API field name
        """Photo, document, video, audio or sticker by public https link or uploaded id."""
        if type not in MEDIA_TYPES:
            raise ValidationError("Media type must be one of " + ", ".join(MEDIA_TYPES))
        if not isinstance(media, dict):
            raise ValidationError("Media must be a dict")
        has_link = media.get("link") is not None
        has_id = media.get("id") is not None
        if has_link == has_id:
            raise ValidationError("Give exactly one of link or id")
        out = {}
        if has_link:
            if not isinstance(media["link"], str) or not re.fullmatch(r"https://\S+", media["link"], re.I):
                raise ValidationError("Media link must be a public https:// address")
            out["link"] = media["link"]
        else:
            if type == "sticker":
                raise ValidationError("Send stickers by link")
            mid = s(media["id"])
            if mid is None or is_blank(mid):
                raise ValidationError("Media id is empty")
            out["id"] = mid
        if media.get("filename") is not None:
            if type != "document":
                raise ValidationError("filename is only for documents")
            out["filename"] = require_text(media["filename"], "filename", 240)
        if media.get("caption") is not None:
            if type in ("audio", "sticker"):
                raise ValidationError("A caption can't be sent with " + type)
            out["caption"] = require_text(media["caption"], "Caption", 1024)
        return self.send({"to": to, "type": type, type: out}, **options)

    def send_buttons(self, to, body, buttons, header=None, footer=None, **options):
        """Up to 3 reply buttons: [{"id": .., "title": ..}] (titles up to 20 characters)."""
        require_text(body, "Text", 1024)
        if not isinstance(buttons, (list, tuple)) or not 1 <= len(buttons) <= 3:
            raise ValidationError("Give 1 to 3 buttons")
        ids, titles, out = set(), set(), []
        for i, b in enumerate(buttons):
            if not isinstance(b, dict):
                raise ValidationError("Button %d must be {id, title}" % (i + 1))
            bid = require_text(b.get("id"), "Button %d id" % (i + 1), 256)
            title = require_text(b.get("title"), "Button %d title" % (i + 1), 20)
            if bid in ids:
                raise ValidationError('Button id "%s" is used twice' % bid)
            if title in titles:
                raise ValidationError('Button title "%s" is used twice' % title)
            ids.add(bid)
            titles.add(title)
            out.append({"type": "reply", "reply": {"id": bid, "title": title}})
        interactive = {"type": "button", "body": {"text": body}, "action": {"buttons": out}}
        self._header_footer(interactive, header, footer)
        return self.send({"to": to, "type": "interactive", "interactive": interactive}, **options)

    def send_list(self, to, body, button_label, sections, header=None, footer=None, **options):
        """A list menu: up to 10 rows in all. sections = [{"title": .., "rows": [{"id", "title", "description"}]}]"""
        require_text(body, "Text", 4096)
        require_text(button_label, "List button label", 20)
        if not isinstance(sections, (list, tuple)) or not 1 <= len(sections) <= 10:
            raise ValidationError("Give 1 to 10 sections")
        ids, total, out = set(), 0, []
        for si, sec in enumerate(sections):
            if not isinstance(sec, dict) or not isinstance(sec.get("rows"), (list, tuple)) or not sec["rows"]:
                raise ValidationError("Section %d needs rows" % (si + 1))
            section = {}
            title = _optional_text(sec.get("title"), "Section %d title" % (si + 1), 24)
            if title is not None:
                section["title"] = title
            elif len(sections) > 1:
                raise ValidationError("Every section needs a title when there is more than one")
            rows = []
            for ri, r in enumerate(sec["rows"]):
                total += 1
                if not isinstance(r, dict):
                    raise ValidationError("Row %d must be {id, title}" % (ri + 1))
                rid = require_text(r.get("id"), "Row %d id" % (ri + 1), 200)
                if rid in ids:
                    raise ValidationError('Row id "%s" is used twice' % rid)
                ids.add(rid)
                row = {"id": rid, "title": require_text(r.get("title"), "Row %d title" % (ri + 1), 24)}
                d = _optional_text(r.get("description"), "Row %d description" % (ri + 1), 72)
                if d is not None:
                    row["description"] = d
                rows.append(row)
            section["rows"] = rows
            out.append(section)
        if total > 10:
            raise ValidationError("A list can have at most 10 rows in all")
        interactive = {"type": "list", "body": {"text": body}, "action": {"button": button_label, "sections": out}}
        self._header_footer(interactive, header, footer)
        return self.send({"to": to, "type": "interactive", "interactive": interactive}, **options)

    def send_link_button(self, to, body, display_text, url, header=None, footer=None, **options):
        require_text(body, "Text", 1024)
        require_text(display_text, "Button text", 20)
        if not isinstance(url, str) or not re.fullmatch(r"https?://\S+", url, re.I):
            raise ValidationError("Button link must start with https://")
        interactive = {"type": "cta_url", "body": {"text": body},
                       "action": {"name": "cta_url", "parameters": {"display_text": display_text, "url": url}}}
        self._header_footer(interactive, header, footer)
        return self.send({"to": to, "type": "interactive", "interactive": interactive}, **options)

    def send_location(self, to, location, **options):
        if not isinstance(location, dict):
            raise ValidationError("Location must be a dict")
        lat, lon = location.get("latitude"), location.get("longitude")
        if not is_number(lat) or not -90 <= lat <= 90:
            raise ValidationError("Latitude must be between -90 and 90")
        if not is_number(lon) or not -180 <= lon <= 180:
            raise ValidationError("Longitude must be between -180 and 180")
        loc = {"latitude": lat, "longitude": lon}
        name = _optional_text(location.get("name"), "Location name", 1000)
        address = _optional_text(location.get("address"), "Location address", 1000)
        if name is not None:
            loc["name"] = name
        if address is not None:
            loc["address"] = address
        return self.send({"to": to, "type": "location", "location": loc}, **options)

    def send_contacts(self, to, contacts, **options):
        if not isinstance(contacts, (list, tuple)) or not contacts:
            raise ValidationError("Give at least one contact")
        for i, c in enumerate(contacts):
            fn = c.get("name", {}).get("formatted_name") if isinstance(c, dict) and isinstance(c.get("name"), dict) else None
            if not isinstance(fn, str) or is_blank(fn):
                raise ValidationError("Contact %d needs name.formatted_name" % (i + 1))
        return self.send({"to": to, "type": "contacts", "contacts": list(contacts)}, **options)

    def send_reaction(self, to, message_id, emoji, **options):
        """React to a customer's message; an empty emoji removes the reaction."""
        require_text(message_id, "Message id", 512)
        require_text(emoji, "Emoji", 10, allow_empty=True)
        return self.send({"to": to, "type": "reaction", "reaction": {"message_id": message_id, "emoji": emoji}}, **options)

    def mark_read(self, message_id):
        """Blue ticks on a customer's message (and those before it)."""
        pnid = self._need_phone_number_id()
        require_text(message_id, "Message id", 512)
        _, _, raw = self._request("POST", "/%s/messages" % _enc(pnid),
                                  json_body={"messaging_product": "whatsapp", "status": "read", "message_id": message_id})
        data = _json(raw)
        return isinstance(data, dict) and data.get("success") is True

    # ------------------------------------------------------------------ files

    def upload_media(self, data, filename, mime_type):
        """Upload a file (bytes, up to 10 MB) and get an id to use in messages for 30 days."""
        pnid = self._need_phone_number_id()
        if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
            raise ValidationError("The file is empty")
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValidationError("Files can be up to 10 MB")
        require_text(filename, "File name", 240)
        if re.search(r'["\r\n\\]', filename):
            raise ValidationError('File name has a character that is not allowed (" \\ or a line break)')
        mime = mime_type.split(";")[0].strip().lower() if isinstance(mime_type, str) else ""
        if mime not in UPLOAD_MIME_TYPES:
            raise ValidationError('File type "%s" can\'t be uploaded (stickers go by link)' % mime_type)
        boundary = "----SpringEdgeWhatsApp" + os.urandom(16).hex()
        b = boundary.encode()
        body = (b"--" + b + b'\r\nContent-Disposition: form-data; name="messaging_product"\r\n\r\nwhatsapp\r\n'
                + b"--" + b + b'\r\nContent-Disposition: form-data; name="type"\r\n\r\n' + mime.encode() + b"\r\n"
                + b"--" + b + b'\r\nContent-Disposition: form-data; name="file"; filename="' + filename.encode("utf-8")
                + b'"\r\nContent-Type: ' + mime.encode() + b"\r\n\r\n" + bytes(data) + b"\r\n"
                + b"--" + b + b"--\r\n")
        status, _, raw = self._request("POST", "/%s/media" % _enc(pnid), body=body,
                                       content_type="multipart/form-data; boundary=" + boundary)
        res = _json(raw)
        fid = s(res.get("id")) if isinstance(res, dict) else None
        if not fid:
            raise SpringEdgeWhatsAppError("The upload reply had no file id", "unknown", http_status=status)
        return fid

    def get_media(self, media_id):
        require_text(media_id, "Media id", 256)
        _, _, raw = self._request("GET", "/" + _enc(media_id))
        o = _json(raw)
        o = o if isinstance(o, dict) else {}
        return {"id": s(o.get("id")) or media_id, "url": s(o.get("url")), "mime_type": s(o.get("mime_type")),
                "sha256": s(o.get("sha256")), "file_size": to_int(o.get("file_size"))}

    def download_media(self, media_id):
        """Download a file a customer sent (kept 90 days). Returns bytes."""
        require_text(media_id, "Media id", 256)
        _, _, raw = self._request("GET", "/media/" + _enc(media_id), accept="*/*")
        return raw

    # ------------------------------------------------------------------ lookups

    def get_status(self, message_id):
        require_text(message_id, "Message id", 512)
        _, _, raw = self._request("GET", "/messages/" + _enc(message_id))
        o = _json(raw)
        o = o if isinstance(o, dict) else {}
        pricing = o.get("pricing") if isinstance(o.get("pricing"), dict) else {}
        return {"message_id": s(o.get("id")) or message_id, "status": s(o.get("status")),
                "timestamp": to_int(o.get("timestamp")), "recipient": s(o.get("recipient_id")),
                "reference": s(o.get("biz_opaque_callback_data")), "category": s(pricing.get("category")),
                "errors": normalize_errors(o.get("errors"))}

    def list_templates(self, name=None, status=None):
        waba = self._need_waba_id()
        q = []
        if name is not None:
            q.append("name=" + _enc(require_text(name, "Template name", 512)))
        if status is not None:
            st = str(status).upper()
            if st not in TEMPLATE_STATUSES:
                raise ValidationError("Template status must be one of " + ", ".join(TEMPLATE_STATUSES))
            q.append("status=" + st)
        path = "/%s/message_templates" % _enc(waba) + ("?" + "&".join(q) if q else "")
        return self._data_list(self._request("GET", path))

    def list_numbers(self):
        waba = self._need_waba_id()
        return self._data_list(self._request("GET", "/%s/phone_numbers" % _enc(waba)))

    def test_connection(self):
        """Checks the key and IDs without sending anything."""
        numbers = self.list_numbers()
        match = None
        if self.phone_number_id:
            match = next((n for n in numbers if s(n.get("id")) == self.phone_number_id), None)
        return {
            "ok": match is not None if self.phone_number_id else len(numbers) > 0,
            "phone_number_found": match is not None,
            "display_phone_number": s(match.get("display_phone_number")) if match else None,
            "verified_name": s(match.get("verified_name")) if match else None,
            "quality_rating": s(match.get("quality_rating")) if match else None,
            "numbers": len(numbers),
        }

    # ------------------------------------------------------------------ internals

    @staticmethod
    def _data_list(res):
        status, _, raw = res
        data = _json(raw)
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise SpringEdgeWhatsAppError("Unexpected reply: no data list", "unknown", http_status=status)
        return [x for x in data["data"] if isinstance(x, dict)]

    def _need_phone_number_id(self):
        if not self.phone_number_id:
            raise ValidationError("Phone number ID is not set")
        return self.phone_number_id

    def _need_waba_id(self):
        if not self.waba_id:
            raise ValidationError("WhatsApp Business Account ID (WABA ID) is not set")
        return self.waba_id

    @staticmethod
    def _header_footer(interactive, header, footer):
        h = _optional_text(header, "Header", 60)
        f = _optional_text(footer, "Footer", 60)
        if h is not None:
            interactive["header"] = {"type": "text", "text": h}
        if f is not None:
            interactive["footer"] = {"text": f}

    @staticmethod
    def _apply_options(body, idempotency_key, reference, reply_to):
        if reference is not None:
            if not isinstance(reference, str) or not 1 <= len(reference) <= 512:
                raise ValidationError("Reference must be 1 to 512 characters")
            body["biz_opaque_callback_data"] = reference
        if reply_to is not None:
            body["context"] = {"message_id": require_text(reply_to, "reply_to", 512)}
        if idempotency_key is not None:
            if not isinstance(idempotency_key, str) or not re.fullmatch(r"[\x21-\x7E]{1,100}", idempotency_key):
                raise ValidationError("Idempotency key must be 1 to 100 printable characters without spaces")
            return idempotency_key
        return None

    def _request(self, method, path, json_body=None, body=None, content_type=None, idempotency_key=None, accept=None):
        headers = {"apikey": self._api_key, "accept": accept or "application/json", "user-agent": self._user_agent}
        data = None
        if json_body is not None:
            try:
                data = json.dumps(json_body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
            except (TypeError, ValueError) as e:
                raise ValidationError("Message could not be turned into JSON: %s" % e)
            headers["content-type"] = "application/json"
        elif body is not None:
            data = bytes(body)
            headers["content-type"] = content_type or "application/octet-stream"
        if idempotency_key:
            headers["idempotency-key"] = idempotency_key
        url = self._base_url + path
        attempt = 0
        while True:
            try:
                status, rh, raw = self._transport(method, url, dict(headers), data, self._timeout_ms)
            except Exception as e:  # noqa: BLE001 - any transport failure means "no clear answer"
                raise SpringEdgeWhatsAppError("No answer from SpringEdge (%s): the message may or may not have been sent" % e,
                                              "unknown", details=str(e))
            rh = {str(k).lower(): v for k, v in (rh or {}).items()}
            raw = raw if isinstance(raw, (bytes, bytearray)) else str(raw or "").encode("utf-8")
            if status == 429 and attempt < self._max_retries:
                wait = min(60, max(1, _retry_after(rh) or 1))
                self._sleep(wait * 1000)
                attempt += 1
                continue
            if 200 <= status < 300:
                return status, rh, bytes(raw)
            raise _error_from_response(status, rh, bytes(raw))

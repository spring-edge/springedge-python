"""Runs the shared WhatsApp cases in tests/spec/whatsapp-vectors.json. Usage: python -m unittest discover -s tests"""
import base64
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import springedge  # noqa: E402
from springedge import whatsapp as wa  # noqa: E402

with open(os.path.join(os.path.dirname(__file__), "spec", "whatsapp-vectors.json"), encoding="utf-8") as f:
    V = json.load(f)


def snake(name):
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()


def to_snake(v):
    if isinstance(v, dict):
        return {snake(k): to_snake(x) for k, x in v.items()}
    if isinstance(v, list):
        return [to_snake(x) for x in v]
    return v


def same(a, b):
    """Strict equality that also tells int from float and bool from int."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def decode_arg(a):
    if isinstance(a, dict) and list(a.keys()) == ["base64"]:
        return base64.b64decode(a["base64"])
    return a


OPTION_POS = {
    "sendTemplate": 4,
    "sendTemplateWithValues": 3,
    "sendText": 2,
    "sendMedia": 3,
    "sendButtons": 3,
    "sendList": 4,
    "sendLinkButton": 4,
    "sendLocation": 2,
    "sendContacts": 2,
    "sendReaction": 3,
    "send": 1,
    "listTemplates": 0,
}


def call(client, name, args):
    args = [decode_arg(a) for a in args]
    kwargs = {}
    pos = OPTION_POS.get(name)
    if pos is not None and len(args) > pos:
        kwargs = {snake(k): v for k, v in args[pos].items()}
        args = args[:pos]
    return getattr(client, snake(name))(*args, **kwargs)


def parse_multipart(ctype, body):
    boundary = ctype.split("boundary=")[1].encode()
    parts = {}
    for chunk in body.split(b"--" + boundary):
        if chunk in (b"", b"--\r\n") or chunk.startswith(b"--"):
            continue
        chunk = chunk[2:-2]
        head, content = chunk.split(b"\r\n\r\n", 1)
        head = head.decode()
        name = re.search(r'name="([^"]*)"', head).group(1)
        fn = re.search(r'filename="([^"]*)"', head)
        ct = re.search(r"Content-Type: (.*)", head, re.I)
        parts[name] = {
            "content": content,
            "filename": fn.group(1) if fn else None,
            "ctype": ct.group(1).strip() if ct else None,
        }
    return parts


ERROR_ATTR = {
    "kind": "kind",
    "code": "code",
    "httpStatus": "http_status",
    "details": "details",
    "retryAfter": "retry_after",
    "canFallBackToSms": "can_fall_back_to_sms",
}


class WhatsAppVectors(unittest.TestCase):
    def test_phone(self):
        for c in V["phone"]:
            with self.subTest(input=c["input"]):
                if c.get("error"):
                    with self.assertRaises(wa.ValidationError, msg=repr(c["input"])):
                        wa.normalize_phone(c["input"])
                else:
                    self.assertEqual(wa.normalize_phone(c["input"]), c["output"], repr(c["input"]))
        with self.assertRaises(wa.ValidationError):
            wa.normalize_phone(True)
        with self.assertRaises(wa.ValidationError):
            wa.normalize_phone("९८७६५४३२१०")

    def test_idempotency(self):
        for c in V["idempotencyKey"]:
            with self.subTest(parts=c["parts"]):
                if c.get("error"):
                    with self.assertRaises(wa.ValidationError):
                        wa.idempotency_key(*c["parts"])
                else:
                    self.assertEqual(wa.idempotency_key(*c["parts"]), c["output"])

    def test_templates(self):
        for t in V["templates"]:
            with self.subTest(template=t["id"]):
                self.assertTrue(same(wa.template_requirements(t["template"]), to_snake(t["requirements"])), t["id"])
                for i, c in enumerate(t["cases"]):
                    name = "%s #%d" % (t["id"], i)
                    if c.get("error"):
                        with self.assertRaises(wa.ValidationError, msg=name):
                            wa.build_template_components(t["template"], c["values"])
                    else:
                        got = wa.build_template_components(t["template"], c["values"])
                        self.assertTrue(same(got, c["components"]), "%s: %s" % (name, got))

    def test_requests(self):
        for r in V["requests"]:
            with self.subTest(r["id"]):
                self._run_request(r)

    def _run_request(self, r):
        sent, sleeps = [], []
        queue = list(r["responses"])

        def transport(method, url, headers, body, timeout_ms):
            sent.append({"method": method, "url": url, "headers": headers, "body": body})
            if not queue:
                raise RuntimeError("unexpected extra request")
            nxt = queue.pop(0)
            if "throw" in nxt:
                raise wa.TransportError(nxt["throw"])
            if "json" in nxt:
                b = json.dumps(nxt["json"]).encode()
            elif "base64" in nxt:
                b = base64.b64decode(nxt["base64"])
            else:
                b = nxt.get("text", "").encode()
            return nxt["status"], dict(nxt.get("headers", {})), b

        cfg = dict(V["config"])
        cfg.update(r.get("config", {}))
        client = wa.WhatsAppClient(**{snake(k): v for k, v in cfg.items()}, transport=transport, sleep=sleeps.append)
        result, error = None, None
        try:
            result = call(client, r["call"], r["args"])
        except Exception as e:  # noqa: BLE001
            error = e
        if "error" in r:
            self.assertIsInstance(error, wa.SpringEdgeWhatsAppError, repr(error))
            self.assertIsInstance(error, springedge.SpringEdgeError, repr(error))
            for k, v in r["error"].items():
                self.assertTrue(same(getattr(error, ERROR_ATTR[k]), v), "error.%s = %r" % (k, getattr(error, ERROR_ATTR[k])))
        else:
            if error:
                raise error
            if "resultBase64" in r:
                self.assertEqual(base64.b64encode(result).decode(), r["resultBase64"])
            else:
                self.assertTrue(
                    same(result, to_snake(r["result"]) if r["call"] != "listTemplates" and r["call"] != "listNumbers" else r["result"]),
                    repr(result),
                )
        self.assertEqual(len(sent), len(r["expect"]), "number of requests")
        for ex, req in zip(r["expect"], sent):
            self.assertEqual(req["method"], ex["method"])
            self.assertEqual(req["url"], ex["url"])
            for k, v in ex.get("headers", {}).items():
                self.assertEqual(req["headers"].get(k), v, "header " + k)
            for k in ex.get("headersAbsent", []):
                self.assertNotIn(k, req["headers"])
            if "json" in ex:
                self.assertTrue(same(json.loads(req["body"].decode()), ex["json"]), req["body"])
            if ex["method"] == "GET":
                self.assertIsNone(req["body"])
            if "multipart" in ex:
                self.assertTrue(req["headers"]["content-type"].startswith(ex["contentTypePrefix"]))
                parts = parse_multipart(req["headers"]["content-type"], req["body"])
                for k, v in ex["multipart"]["fields"].items():
                    self.assertEqual(parts[k]["content"].decode(), v)
                f = parts[ex["multipart"]["file"]["name"]]
                self.assertEqual(f["filename"], ex["multipart"]["file"]["filename"])
                self.assertEqual(f["ctype"], ex["multipart"]["file"]["contentType"])
                self.assertEqual(base64.b64encode(f["content"]).decode(), ex["multipart"]["file"]["base64"])
        self.assertEqual(sleeps, r.get("sleeps", []))

    def test_webhook_signature(self):
        for c in V["webhookSignature"]:
            with self.subTest(header=c["header"]):
                self.assertEqual(wa.verify_signature(c["body"], c["header"], c["secret"]), c["valid"], repr(c["header"]))
                self.assertEqual(wa.verify_signature(c["body"].encode(), c["header"], c["secret"]), c["valid"])

    def test_webhook_parse(self):
        for c in V["webhookParse"]:
            with self.subTest(c["id"]):
                if c.get("error"):
                    with self.assertRaises(wa.ValidationError, msg=c["id"]):
                        wa.parse_webhook(c["body"])
                    continue
                for raw in (c["body"], c["body"].encode(), json.loads(c["body"])):
                    got = [{k: v for k, v in e.items() if k != "raw"} for e in wa.parse_webhook(raw)]
                    self.assertTrue(same(got, to_snake(c["events"])), "%s: %s" % (c["id"], got))

    def test_handle_and_order(self):
        c = V["webhookSignature"][0]
        self.assertEqual(len(wa.handle_webhook(c["body"], c["header"], c["secret"])), 1)
        with self.assertRaises(wa.ValidationError):
            wa.handle_webhook(c["body"], "sha256=" + "0" * 64, c["secret"])
        for c in V["statusOrder"]:
            with self.subTest(current=c["current"], incoming=c["incoming"]):
                self.assertEqual(wa.should_apply_status(c["current"], c["incoming"]), c["apply"], c)
        for c in V["eventKey"]:
            with self.subTest(key=c["key"]):
                self.assertEqual(wa.event_key(to_snake(c["event"])), c["key"])

    def test_extras(self):
        with self.assertRaises(wa.ValidationError):
            wa.WhatsAppClient(api_key="")
        with self.assertRaises(wa.ValidationError):
            wa.WhatsAppClient(api_key="k", base_url="ftp://x")
        calls = []
        cl = wa.WhatsAppClient(api_key="k", phone_number_id="P", transport=lambda *a: calls.append(a))
        with self.assertRaises(wa.ValidationError):
            cl.upload_media(b"a" * (10 * 1024 * 1024 + 1), "a.pdf", "application/pdf")
        with self.assertRaises(wa.ValidationError):
            cl.send_location("9876543210", {"latitude": True, "longitude": 1})
        with self.assertRaises(wa.ValidationError):
            cl.send({"to": "9876543210", "type": "text", "text": {"body": float("nan")}})
        self.assertEqual(calls, [])

        def boom(*a):
            raise wa.TransportError("boom")

        cl = wa.WhatsAppClient(api_key="SECRET-KEY-123", phone_number_id="P", transport=boom)
        with self.assertRaises(wa.SpringEdgeWhatsAppError) as cm:
            cl.send_text("9876543210", "hi")
        self.assertNotIn("SECRET-KEY-123", str(cm.exception))
        self.assertEqual(cm.exception.kind, "unknown")


if __name__ == "__main__":
    unittest.main()

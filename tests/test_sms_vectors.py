"""Runs the shared SMS cases in tests/spec/sms-vectors.json. Usage: python -m unittest discover -s tests"""
import json
import os
import re
import sys
import unittest
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import springedge as se  # noqa: E402

with open(os.path.join(os.path.dirname(__file__), "spec", "sms-vectors.json"), encoding="utf-8") as f:
    V = json.load(f)


def snake(name):
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()


def same(a, b):
    """Compare nested structures strictly, distinguishing bool from numbers while comparing numbers by value."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return type(a) is type(b) and a == b


def serialize(value):
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, list):
        return [serialize(x) for x in value]
    return value


OPTION_POS = {"send": 2}

ERROR_ATTR = {
    "kind": "kind",
    "smsReason": "sms_reason",
    "httpStatus": "http_status",
    "code": "code",
    "retryAfter": "retry_after",
    "details": "details",
    "canFallBackToSms": "can_fall_back_to_sms",
    "message": "message",
}


def call(client, name, args):
    args = list(args)
    kwargs = {}
    pos = OPTION_POS.get(name)
    if pos is not None and len(args) > pos:
        kwargs = {snake(k): v for k, v in args[pos].items()}
        args = args[:pos]
    return getattr(client, snake(name))(*args, **kwargs)


class SmsVectors(unittest.TestCase):
    def test_sms_phone(self):
        for c in V["smsPhone"]:
            with self.subTest(input=c["input"]):
                if c.get("error"):
                    with self.assertRaises(se.ValidationError):
                        se.normalize_indian_mobile(c["input"])
                else:
                    self.assertEqual(se.normalize_indian_mobile(c["input"]), c["output"])

    def test_recipients(self):
        for c in V["recipients"]:
            with self.subTest(input=c["input"]):
                if c.get("error"):
                    with self.assertRaises(se.ValidationError):
                        se.sms_recipients(c["input"])
                else:
                    self.assertEqual(se.sms_recipients(c["input"]), c["output"])

    def test_needs_unicode(self):
        for c in V["needsUnicode"]:
            with self.subTest(text=c["text"]):
                self.assertIs(se.needs_unicode(c["text"]), c["unicode"])

    def test_count_parts(self):
        for c in V["countParts"]:
            with self.subTest(text=c["text"]):
                got = se.count_parts(c["text"]).to_dict()
                self.assertTrue(same(got, c["result"]), "%r != %r" % (got, c["result"]))

    def test_fill_template(self):
        for i, c in enumerate(V["fillTemplate"]):
            with self.subTest(case=i, template=c["template"]):
                if c.get("error"):
                    with self.assertRaises(se.ValidationError):
                        se.fill_template(c["template"], c["values"])
                else:
                    self.assertEqual(se.fill_template(c["template"], c["values"]), c["output"])

    def test_delivery_report(self):
        for i, c in enumerate(V["deliveryReport"]):
            with self.subTest(case=i, params=c["params"]):
                if c.get("error"):
                    with self.assertRaises(se.ValidationError):
                        se.parse_delivery_report(c["params"])
                else:
                    got = se.parse_delivery_report(c["params"]).to_dict()
                    self.assertTrue(same(got, c["result"]), "%r != %r" % (got, c["result"]))

    def test_status_info(self):
        for c in V["statusInfo"]:
            with self.subTest(status=c["status"]):
                self.assertIs(se.is_final_status(c["status"]), c["final"])
                self.assertIs(se.is_delivered_status(c["status"]), c["delivered"])
                self.assertEqual(se.describe_status(c["status"]), c["description"])

    def test_sms_reason(self):
        for c in V["smsReason"]:
            with self.subTest(text=c["text"]):
                self.assertEqual(se.sms_error_reason(c["text"]), c["reason"])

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
                raise se.TransportError(nxt["throw"])
            if "json" in nxt:
                b = json.dumps(nxt["json"]).encode("utf-8")
            else:
                b = nxt.get("text", "").encode("utf-8")
            return nxt["status"], dict(nxt.get("headers", {})), b

        cfg = dict(V["config"])
        cfg.update(r.get("config", {}))
        client = se.SmsClient(**{snake(k): v for k, v in cfg.items()}, transport=transport, sleep=sleeps.append)
        result, error = None, None
        try:
            result = call(client, r["call"], r["args"])
        except Exception as e:  # noqa: BLE001
            error = e

        if "error" in r:
            self.assertIsInstance(error, se.SpringEdgeError, repr(error))
            for k, v in r["error"].items():
                attr = ERROR_ATTR[k]
                got = getattr(error, attr)
                self.assertTrue(same(got, v), "error.%s = %r, expected %r" % (attr, got, v))
        else:
            if error:
                raise error
            got = serialize(result)
            self.assertTrue(same(got, r["result"]), "%r != %r" % (got, r["result"]))

        self.assertEqual(len(sent), len(r["expect"]), "number of requests")
        for ex, req in zip(r["expect"], sent):
            self.assertEqual(req["method"], ex["method"])
            self.assertEqual(req["url"], ex["url"])
            for k, v in ex.get("headers", {}).items():
                self.assertEqual(req["headers"].get(k), v, "header " + k)
            for k in ex.get("headersAbsent", []):
                self.assertNotIn(k, req["headers"])
            if "form" in ex:
                self.assertIsNotNone(req["body"])
                raw_form = urllib.parse.parse_qs(req["body"].decode("utf-8"), keep_blank_values=True)
                for k, vals in raw_form.items():
                    self.assertEqual(len(vals), 1, "multiple values for %s" % k)
                form = {k: vals[0] for k, vals in raw_form.items()}
                self.assertEqual(form, ex["form"])
        self.assertEqual(sleeps, r.get("sleeps", []))


if __name__ == "__main__":
    unittest.main()

"""Unit tests for constructors, error redaction, SpringEdge wiring, and SMS/WhatsApp helpers."""
import json
import os
import sys
import unittest
import urllib.parse
from dataclasses import FrozenInstanceError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import springedge  # noqa: E402
from springedge import whatsapp as wa  # noqa: E402
from springedge.whatsapp import phone as wa_phone  # noqa: E402


class ConstructorTests(unittest.TestCase):
    def test_sms_client_validation(self):
        for bad_key in ("", "   ", None, 123):
            with self.subTest(api_key=bad_key):
                with self.assertRaises(springedge.ValidationError):
                    springedge.SmsClient(api_key=bad_key)

        for bad_url in ("", "ftp://sms.test", "sms.test/api", 123):
            with self.subTest(base_url=bad_url):
                with self.assertRaises(springedge.ValidationError):
                    springedge.SmsClient(api_key="key", base_url=bad_url)

        for bad_timeout in (0, -1, True, "30", float("nan")):
            with self.subTest(timeout_ms=bad_timeout):
                with self.assertRaises(springedge.ValidationError):
                    springedge.SmsClient(api_key="key", timeout_ms=bad_timeout)

        for bad_sec in (0, -0.5, True, "30", float("inf")):
            with self.subTest(timeout=bad_sec):
                with self.assertRaises(springedge.ValidationError):
                    springedge.SmsClient(api_key="key", timeout=bad_sec)

        with self.assertRaises(springedge.ValidationError):
            springedge.SmsClient(api_key="key", sender=123)
        with self.assertRaises(springedge.ValidationError):
            springedge.SmsClient(api_key="key", user_agent=123)
        with self.assertRaises(springedge.ValidationError):
            springedge.SmsClient(api_key="key", max_retries=True)

        c = springedge.SmsClient(
            api_key="  key-1  ",
            sender="   ",
            base_url="https://sms.test/api///",
            timeout=2.5,
            max_retries=-3,
            user_agent="   ",
        )
        self.assertIsNone(c.sender)
        self.assertEqual(c._api_key, "key-1")
        self.assertEqual(c._base_url, "https://sms.test/api")
        self.assertEqual(c._timeout_ms, 2500)
        self.assertEqual(c._max_retries, 0)
        self.assertIsNone(c._user_agent)

    def test_combined_client_validation(self):
        with self.assertRaises(springedge.ValidationError):
            springedge.SpringEdge(api_key="")
        with self.assertRaises(springedge.ValidationError):
            springedge.SpringEdge(api_key="k", sms_base_url="ftp://x")
        with self.assertRaises(springedge.ValidationError):
            springedge.SpringEdge(api_key="k", whatsapp_base_url="ftp://x")
        with self.assertRaises(springedge.ValidationError):
            springedge.SpringEdge(api_key="k", whatsapp_base_url=123)
        with self.assertRaises(springedge.ValidationError):
            springedge.SpringEdge(api_key="k", timeout_ms=0)


class ApiKeyRedactionTests(unittest.TestCase):
    def test_api_key_never_in_sms_error_messages(self):
        secret = "SECRET KEY+123/xyz"

        def boom(*_args):
            encoded = urllib.parse.quote_plus(secret)
            raise springedge.TransportError("failed with %s and %s" % (secret, encoded))

        client = springedge.SmsClient(api_key=secret, sender="SEDEMO", transport=boom)
        with self.assertRaises(springedge.SpringEdgeError) as cm:
            client.send("9876543210", "Hello")
        self.assertNotIn(secret, str(cm.exception))
        self.assertNotIn(urllib.parse.quote_plus(secret), str(cm.exception))
        self.assertNotIn(secret, cm.exception.details or "")

        for status, body in (
            (200, json.dumps({"error": "Invalid API Key: " + secret}).encode("utf-8")),
            (429, ("rate limit " + secret).encode("utf-8")),
            (500, ("server crash " + secret).encode("utf-8")),
            (200, ("bad reply " + secret).encode("utf-8")),
        ):
            with self.subTest(status=status):
                cl = springedge.SmsClient(
                    api_key=secret,
                    sender="SEDEMO",
                    max_retries=0,
                    transport=lambda *_a, s=status, b=body: (s, {}, b),
                )
                with self.assertRaises(springedge.SpringEdgeError) as err_ctx:
                    cl.get_balance()
                self.assertNotIn(secret, str(err_ctx.exception))
                self.assertNotIn(secret, err_ctx.exception.details or "")

    def test_api_key_never_in_whatsapp_error_messages(self):
        def boom(*_args):
            raise springedge.TransportError("socket timeout")

        wa_client = springedge.WhatsAppClient(api_key="WA-SECRET-KEY-999", phone_number_id="PN1", transport=boom)
        with self.assertRaises(springedge.SpringEdgeError) as cm:
            wa_client.send_text("9876543210", "hi")
        self.assertNotIn("WA-SECRET-KEY-999", str(cm.exception))


class SpringEdgePassthroughTests(unittest.TestCase):
    def test_settings_passed_to_sms_whatsapp_and_whatsapp_for(self):
        recorded = []
        sleeps = []
        queue = [
            (429, {"Retry-After": "2"}, b""),
            (200, {}, json.dumps({"groupID": 1, "MessageIDs": "1-1", "status": "AWAITED-DLR"}).encode("utf-8")),
            (200, {}, json.dumps({"messages": [{"id": "wamid.1"}], "contacts": [{"wa_id": "919876543210", "input": "919876543210"}]}).encode("utf-8")),
            (200, {}, json.dumps({"data": []}).encode("utf-8")),
        ]

        def transport(method, url, headers, body, timeout_ms):
            recorded.append({"method": method, "url": url, "headers": headers, "body": body, "timeout_ms": timeout_ms})
            return queue.pop(0)

        se = springedge.SpringEdge(
            api_key="my-secret-key",
            sender="MYHDR",
            phone_number_id="PN-1",
            waba_id="WABA-1",
            sms_base_url="https://sms.example.test/api/",
            whatsapp_base_url="https://wa.example.test/v1/",
            timeout_ms=4500,
            max_retries=1,
            transport=transport,
            sleep=sleeps.append,
            user_agent="acme-sdk/2.0",
        )

        sms_res = se.sms.send("9876543210", "Your OTP is 1234")
        self.assertEqual(sms_res.group_id, "1")
        self.assertEqual(sleeps, [2000])
        self.assertEqual(recorded[0]["url"], "https://sms.example.test/api/web/send")
        self.assertEqual(recorded[0]["timeout_ms"], 4500)
        self.assertEqual(recorded[0]["headers"]["user-agent"], "acme-sdk/2.0")
        form = urllib.parse.parse_qs(recorded[0]["body"].decode("utf-8"), keep_blank_values=True)
        self.assertEqual(form["apikey"], ["my-secret-key"])
        self.assertEqual(form["sender"], ["MYHDR"])

        wa_res = se.whatsapp.send_text("9876543210", "hi")
        self.assertEqual(wa_res["message_id"], "wamid.1")
        self.assertEqual(recorded[2]["url"], "https://wa.example.test/v1/PN-1/messages")
        self.assertEqual(recorded[2]["timeout_ms"], 4500)
        self.assertEqual(recorded[2]["headers"]["apikey"], "my-secret-key")
        self.assertEqual(recorded[2]["headers"]["user-agent"], "acme-sdk/2.0")

        other = se.whatsapp_for("PN-2", "WABA-2")
        self.assertEqual(other.phone_number_id, "PN-2")
        self.assertEqual(other.waba_id, "WABA-2")
        self.assertEqual(other.list_templates(), [])
        self.assertEqual(recorded[3]["url"], "https://wa.example.test/v1/WABA-2/message_templates")
        self.assertEqual(recorded[3]["timeout_ms"], 4500)
        self.assertEqual(recorded[3]["headers"]["apikey"], "my-secret-key")
        self.assertEqual(recorded[3]["headers"]["user-agent"], "acme-sdk/2.0")

        same_waba = se.whatsapp_for("PN-3")
        self.assertEqual(same_waba.phone_number_id, "PN-3")
        self.assertEqual(same_waba.waba_id, "WABA-1")

        se_sec = springedge.SpringEdge(api_key="k", timeout=1.5, transport=transport, sleep=sleeps.append)
        self.assertEqual(se_sec.sms._timeout_ms, 1500)
        self.assertEqual(se_sec.whatsapp._timeout_ms, 1500)
        self.assertEqual(se_sec.whatsapp_for("PN-4")._timeout_ms, 1500)


class HelpersAndExportsTests(unittest.TestCase):
    def test_exports_and_error_aliases(self):
        self.assertEqual(springedge.VERSION, "1.0.0")
        self.assertEqual(springedge.__version__, "1.0.0")
        self.assertIs(springedge.SpringEdgeError, wa.SpringEdgeWhatsAppError)
        self.assertIs(springedge.SpringEdgeError, springedge.errors.SpringEdgeError)
        self.assertIs(springedge.ValidationError, wa.ValidationError)
        self.assertIs(springedge.TransportError, wa.TransportError)
        self.assertIs(springedge.normalize_phone, wa.normalize_phone)
        self.assertIs(springedge.normalize_indian_mobile, wa_phone.normalize_indian_mobile)

    def test_frozen_models_and_methods(self):
        st = springedge.SmsStatus(message_id="1-1", recipient="919876543210", status="DELIVRD", updated_at="2026-12-21")
        self.assertTrue(st.is_final)
        self.assertTrue(st.is_delivered)
        self.assertEqual(st.describe(), "Delivered")
        with self.assertRaises(FrozenInstanceError):
            st.status = "FAILED"  # type: ignore[misc]

        tpl = springedge.SmsTemplate(text="Code {#var#} for {#var#}", variables=2)
        self.assertEqual(tpl.fill("1234", "order"), "Code 1234 for order")
        self.assertEqual(tpl.to_dict(), {"text": "Code {#var#} for {#var#}", "variables": 2})

        rpt = springedge.parse_delivery_report({"messageid": ["61-1"], "status": ["UNDELIV"], "recipient": [""]})
        self.assertTrue(rpt.is_final)
        self.assertFalse(rpt.is_delivered)
        self.assertEqual(rpt.to_dict(), {"messageId": "61-1", "status": "UNDELIV", "recipient": None, "label": None})

        self.assertEqual(springedge.normalize_indian_mobile(9876543210), "919876543210")
        with self.assertRaises(springedge.ValidationError):
            springedge.normalize_indian_mobile(5876543210)


if __name__ == "__main__":
    unittest.main()

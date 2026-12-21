"""End-to-end WhatsApp and SMS checks over real HTTP against mock-server. MOCK_URL=http://127.0.0.1:8787"""
import http.server
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import springedge  # noqa: E402

MOCK = (os.environ.get("MOCK_URL") or os.environ.get("BASE_URL") or "http://127.0.0.1:8787").rstrip("/")
SMS_BASE = MOCK + "/api"
WA_BASE = MOCK + "/v1"
n = 0


def ok(cond, msg):
    global n
    assert cond, msg
    n += 1


def rejects(fn, check, msg):
    global n
    try:
        fn()
    except springedge.SpringEdgeError as e:
        assert check(e), "%s: kind=%s code=%s sms_reason=%s" % (msg, e.kind, e.code, e.sms_reason)
        n += 1
        return
    raise AssertionError(msg + ": no error")


def ctl(path, body=None):
    req = urllib.request.Request(
        WA_BASE + path,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read().decode("utf-8"))


ctl("/__mock/reset", {})
se = springedge.SpringEdge(
    api_key="test-key",
    sender="SEDEMO",
    phone_number_id="PNID-MOCK",
    waba_id="WABA-MOCK",
    sms_base_url=SMS_BASE,
    whatsapp_base_url=WA_BASE,
)
c = se.whatsapp
sms = se.sms

# ------------------------------------------------------------------ WhatsApp
conn = c.test_connection()
ok(conn["ok"] and conn["phone_number_found"] and conn["verified_name"] == "Mock Business", "test_connection")
templates = c.list_templates(status="APPROVED")
ok(len(templates) == 5, "list_templates")
tpl = {t["name"]: t for t in templates}
key = springedge.idempotency_key("it", "order", 1042, "shipped")
r1 = c.send_template_with_values("98765 43210", tpl["order_update"], {"body": ["Asha", "#1042"]}, idempotency_key=key, reference="order-1042")
r2 = c.send_template_with_values("9876543210", tpl["order_update"], {"body": ["Asha", "#1042"]}, idempotency_key=key, reference="order-1042")
ok(r1["message_id"] == r2["message_id"] and r1["message_status"] == "accepted", "idempotent")
ok(ctl("/__mock/stats")["sends"] == 1, "charged once")
st = c.get_status(r1["message_id"])
ok(st["status"] == "delivered" and st["reference"] == "order-1042", "get_status")
rejects(lambda: c.send_text("9000000001", "hi"), lambda e: e.code == 131047 and e.can_fall_back_to_sms, "window closed")
ok(c.send_text("9876543210", "hello")["message_id"].startswith("wamid."), "send_text")
rejects(
    lambda: c.send_template("9999999999", "order_update", "en", springedge.build_template_components(tpl["order_update"], {"body": ["A", "B"]})),
    lambda e: e.code == 131026,
    "not on WhatsApp",
)
pdf = "%PDF-1.4\n% integration test ₹\n".encode("utf-8")
mid = c.upload_media(pdf, "Invoice 1042.pdf", "application/pdf")
info = c.get_media(mid)
ok(info["mime_type"] == "application/pdf" and info["file_size"] == len(pdf), "upload + get_media")
ok(c.send_template_with_values("9876543210", tpl["invoice_ready"], {"header": {"id": mid}, "body": ["Asha"]})["message_id"], "document header")
ok(c.download_media(mid) == pdf, "download uploaded")
ok(c.download_media("MEDIA-IN-1") == bytes([0xFF, 0xD8, 0xFF, 0, 1, 2, 3]), "download customer file")
ctl("/__mock/fail-next", {"status": 429, "headers": {"Retry-After": "1"}, "body": {"error": {"code": 4}}})
t0 = time.time()
ok(c.send_text("9876543210", "after rate limit")["message_id"] and time.time() - t0 >= 0.9, "retry after 429")
ctl("/__mock/fail-next", {"status": 503, "body": {"error": {"code": 131000}}})
rejects(lambda: c.send_text("9876543210", "x"), lambda e: e.kind == "unknown" and not e.can_fall_back_to_sms, "503")
ok(c.send_template_with_values("9876543210", tpl["appointment_reminder"], {"body": {"first_name": "Asha", "date": "31 Dec"}})["message_id"], "named")
ok(c.send_template_with_values("9876543210", tpl["otp"], {"body": ["482913"]})["message_id"], "otp")
ok(c.send_list("9876543210", "Help?", "Choose", [{"rows": [{"id": "a", "title": "Track"}]}])["message_id"], "list")
ok(c.mark_read("wamid.IN-1") is True, "mark_read")
for kind in ("status", "message"):
    s = ctl("/__mock/webhook-sample?kind=" + kind)
    ev = springedge.handle_webhook(s["body"].encode("utf-8"), s["signature"], s["secret"])
    ok(len(ev) == 1 and ev[0]["kind"] == kind, "webhook " + kind)
bad_wa = springedge.WhatsAppClient(api_key="sms-only-key", phone_number_id="PNID-MOCK", waba_id="WABA-MOCK", base_url=WA_BASE)
rejects(bad_wa.test_connection, lambda e: e.code == 190 and e.kind == "refused", "sms-only key")
dead_wa = springedge.WhatsAppClient(api_key="k", phone_number_id="P", base_url="http://127.0.0.1:1/v1", timeout_ms=2000)
rejects(lambda: dead_wa.send_text("9876543210", "x"), lambda e: e.kind == "unknown", "wa connection refused")

# ------------------------------------------------------------------ SMS
ctl("/__mock/reset", {})
ok(sms.get_balance() == 100, "sms balance 100 after reset")
senders = sms.list_senders()
ok(len(senders) == 2 and any(s.name == "SEDEMO" and s.template_count == 3 for s in senders), "sms list_senders")
sms_tpls = sms.list_templates()
ok(len(sms_tpls) == 3, "sms list_templates")
otp_msg = sms_tpls[0].fill("482913")
sr = sms.send(["9876543210", "+91 98765 43210", "9123456789"], otp_msg)
ok(len(sr.recipients) == 2 and len(sr.message_ids) == 2 and sr.status == "AWAITED-DLR" and sr.group_id is not None, "sms send 2 recipients")
st_sms = sms.get_status(sr.message_ids[0])
ok(st_sms.status == "DELIVRD" and st_sms.is_delivered and st_sms.is_final, "sms get_status DELIVRD")
grp = sms.get_group_status(sr.group_id)
ok(len(grp) == 2 and all(row.is_delivered for row in grp), "sms get_group_status 2 rows")
ok(sms.get_balance() == 98, "sms balance 98")
hi_msg = sms_tpls[2].fill("Asha", "#1042")
hr = sms.send("9876543210", hi_msg)
ok(len(hr.message_ids) == 1, "sms hindi auto unicode")
rejects(
    lambda: sms.send("9876543210", "Unregistered template text"),
    lambda e: e.kind == "refused" and e.sms_reason == "message" and e.can_fall_back_to_sms,
    "sms invalid template match",
)
rejects(
    lambda: sms.list_templates("NOPE12"),
    lambda e: e.kind == "refused" and e.sms_reason == "account",
    "sms bad sender",
)
bad_sms = springedge.SmsClient(api_key="WRONG-SECRET-KEY-999", sender="SEDEMO", base_url=SMS_BASE)
rejects(
    bad_sms.get_balance,
    lambda e: e.kind == "refused" and e.sms_reason == "account" and "WRONG-SECRET-KEY-999" not in str(e),
    "sms wrong key",
)

callbacks = []
cb_event = threading.Event()


class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
        callbacks.append(springedge.parse_delivery_report(qs))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")
        cb_event.set()

    def log_message(self, format, *args):  # noqa: A002
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
thread = threading.Thread(target=srv.serve_forever, daemon=True)
thread.start()
try:
    cb_res = sms.send(
        "9876543210",
        otp_msg,
        callback_url="http://127.0.0.1:%d/dlr" % srv.server_port,
        label="it-cb-1",
    )
    ok(cb_event.wait(timeout=5.0) and len(callbacks) == 1, "sms callback received")
    rpt = callbacks[0]
    ok(
        rpt.message_id == cb_res.message_ids[0]
        and rpt.status == "DELIVRD"
        and rpt.recipient == "919876543210"
        and rpt.label == "it-cb-1"
        and rpt.is_delivered
        and rpt.is_final,
        "sms parse_delivery_report",
    )
finally:
    srv.shutdown()
    srv.server_close()

ctl("/__mock/fail-next", {"status": 429, "headers": {"Retry-After": "1"}, "body": {"error": "rate limit"}})
t0 = time.time()
ok(sms.get_balance() >= 0 and time.time() - t0 >= 0.9, "sms retry after 429")
ctl("/__mock/fail-next", {"status": 503, "text": "upstream error"})
rejects(lambda: sms.send("9876543210", otp_msg), lambda e: e.kind == "unknown" and not e.can_fall_back_to_sms, "sms 503")
dead_sms = springedge.SmsClient(api_key="k", sender="SEDEMO", base_url="http://127.0.0.1:1/api", timeout_ms=2000)
rejects(lambda: dead_sms.send("9876543210", otp_msg), lambda e: e.kind == "unknown" and not e.can_fall_back_to_sms, "sms connection refused")

print("Python %s integration: %d checks passed" % (sys.version.split()[0], n))

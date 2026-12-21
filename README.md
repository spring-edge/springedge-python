# SpringEdge SMS and WhatsApp API for Python

[![Tests](https://github.com/spring-edge/springedge-python/actions/workflows/ci.yml/badge.svg)](https://github.com/spring-edge/springedge-python/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

The official Python library for [SpringEdge](https://www.springedge.com) messaging:

- **SpringEdge SMS for Python**: DLT SMS to Indian numbers with your sender IDs and approved templates, delivery status, credit balance and delivery-report callbacks.
- **SpringEdge WhatsApp for Python**: WhatsApp Business templates, text, files, buttons and lists, delivery status, and signed webhooks.

One API key works for both. Python 3.10 or newer, standard library only, type hints included.

## Contents
- [Install](#install)
- [SpringEdge SMS for Python](#springedge-sms-for-python)
- [SpringEdge WhatsApp for Python](#springedge-whatsapp-for-python)
- [WhatsApp first, SMS if it fails](#whatsapp-first-sms-if-it-fails)
- [Errors](#errors)
- [Settings](#settings)
- [Testing your code](#testing-your-code)
- [Support](#support)

## Install

```bash
pip install springedge
```

Until 1.0.0 is on PyPI, install the wheel from the [latest GitHub release](https://github.com/spring-edge/springedge-python/releases/latest): `pip install springedge-1.0.0-py3-none-any.whl`.

You need a SpringEdge account and an API key (SpringEdge panel → Developers → API Keys). Keep the key out of your code:

```python
import os
from springedge import SpringEdge

spring_edge = SpringEdge(
    os.environ["SPRINGEDGE_API_KEY"],
    sender="SEDEMO",                        # your default SMS sender ID (header)
    phone_number_id="YOUR_PHONE_NUMBER_ID", # WhatsApp, from the SpringEdge panel
    waba_id="YOUR_WABA_ID",                 # WhatsApp Business Account ID
)
```

## SpringEdge SMS for Python

```python
sms = spring_edge.sms

# Send: the text must match one of your DLT-approved templates for that sender ID.
r = sms.send("98765 43210", "Your OTP is 482913. Do not share it.")
print(r.message_ids)                         # ['61-1']

# Several numbers in one request (a list, or text separated by commas)
sms.send(["9876543210", "+91 91234 56789"], "Your OTP is 482913. Do not share it.")

# Fill a template from your account instead of typing the text
otp = sms.list_templates()[0]                # SmsTemplate(text='Your OTP is {#var#}. Do not share it.', variables=1)
sms.send("9876543210", otp.fill("482913"))

# Another sender ID, a delivery-report callback, Unicode (Hindi etc. is detected automatically)
sms.send("9876543210", text, sender="ABCDEF",
         callback_url="https://example.com/sms/delivery", label="order-1042")

# Status, balance, sender IDs
status = sms.get_status("61-1")              # status.status == "DELIVRD", status.is_delivered, status.updated_at
group = sms.get_group_status("61")
credits = sms.get_balance()
senders = sms.list_senders()                 # name, type ("Transactional" / "Promotional"), template_count
```

Numbers can be written the way people type them (`98765 43210`, `+91-98765-43210`, `098765...`); they are sent as `91XXXXXXXXXX`. SMS goes to Indian mobile numbers.

**Delivery reports.** When you pass `callback_url` and `label`, SpringEdge calls your URL with a GET request when the report arrives:

```python
from springedge import parse_delivery_report

@app.get("/sms/delivery")                    # Flask
def delivery():
    report = parse_delivery_report(request.args.to_dict())   # message_id, status, recipient, label
    if report.is_delivered:
        ...                                  # mark as delivered
    return "", 200
```

**Helpers:** `count_parts(text)` (characters and SMS parts, so you know the credits a message uses), `needs_unicode(text)`, `fill_template(template, values)` (checks each value against the DLT rules: not empty, no line break, at most 30 characters), `describe_status("UNDELIV")`, `is_final_status(status)`.

Every result has `to_dict()` (camelCase keys, as in the SpringEdge SDKs for other languages) for logging or JSON.

## SpringEdge WhatsApp for Python

```python
from springedge import idempotency_key

wa = spring_edge.whatsapp

# Templates work any time. Pick one from your account and fill it from plain values:
template = wa.list_templates(name="order_update", status="APPROVED")[0]   # "Hi {{1}}, order {{2}} has shipped."
sent = wa.send_template_with_values(
    "9876543210", template, {"body": ["Asha", "#1042"]},
    idempotency_key=idempotency_key("shop", 1042, "shipped"),  # a retry is never sent or charged twice
    reference="order-1042",                                    # comes back in status and webhooks
)
print(sent["message_id"])                                      # wamid....

# Within 24 hours of the customer's last message you can also send:
wa.send_text("9876543210", "Your order has shipped.")
wa.send_media("9876543210", "document", {"link": "https://example.com/invoice-1042.pdf", "filename": "Invoice 1042.pdf"})
wa.send_buttons("9876543210", "Is tomorrow good for delivery?", [{"id": "yes", "title": "Yes"}, {"id": "change", "title": "Change the date"}])

# Upload a file (up to 10 MB) and use its id
media_id = wa.upload_media(pdf_bytes, "Invoice 1042.pdf", "application/pdf")

# Status and a connection check that sends nothing
st = wa.get_status(sent["message_id"])                         # accepted, sent, delivered, read, failed
check = wa.test_connection()
```

Template values: `body` as a list (`{{1}}`, `{{2}}`) or a dict for named variables (`{{first_name}}`); `header` as `{"text": ...}`, `{"link": ...}` or `{"id": ...}`; `buttons` for URL and copy-code buttons by their place (from 0). Missing or extra values are reported before sending. For authentication (OTP) templates the code is also used for the copy-code button.

**Webhooks.** Check the signature on the raw body, then read flat events:

```python
from springedge import handle_webhook, should_apply_status

@app.post("/whatsapp/webhook")               # Flask
def webhook():
    events = handle_webhook(request.get_data(), request.headers.get("X-Hub-Signature-256"), APP_SECRET)
    for e in events:
        if e["kind"] == "status" and should_apply_status(saved_status, e["status"]):
            ...                              # save e["status"]
        elif e["kind"] == "message":
            ...                              # e["from"], e["text"], e["button"], e["media"], ...
    return "", 200
```

Status updates can arrive twice or out of order: `should_apply_status(current, incoming)` only moves a message forward, and `event_key(event)` gives a key for spotting repeats.

## WhatsApp first, SMS if it fails

Every error says whether the message certainly did not go out, so a fallback can never send twice:

```python
from springedge import SpringEdgeError

try:
    wa.send_template_with_values(phone, template, values)
except SpringEdgeError as e:
    if e.can_fall_back_to_sms:
        sms.send(phone, sms_text)            # WhatsApp certainly did not send it
    else:
        ...                                  # "unknown": it may have been sent; check wa.get_status() later
```

## Errors

Everything raises `SpringEdgeError`. `e.kind` tells you what to do:

| Kind | Meaning | What to do |
|---|---|---|
| `invalid` | Bad input or settings, found before sending (`ValidationError`) | Fix the input |
| `refused` | SpringEdge refused it; nothing was sent or charged | Read `e.details`; for SMS, `e.sms_reason` is `account` (key, balance, sender ID: stop sending), `promo_hours` (promotional SMS only 9 AM to 9 PM) or `message` (this message only, e.g. *Invalid Template Match*) |
| `retry` | Too many requests (HTTP 429), even after the automatic retries | Try later; `e.retry_after` has the seconds |
| `unknown` | No clear answer (timeout, server error) | It may have been sent: check the status, never resend blindly |

Only HTTP 429 is retried automatically (up to 2 times, waiting as SpringEdge asks, at most 60 seconds). The API key never appears in an error message.

## Settings

`SpringEdge(api_key, ...)` (or `SmsClient(api_key, ...)` / `WhatsAppClient(api_key, ...)` for one client):

| Setting | Default | |
|---|---|---|
| `sender` | none | Default SMS sender ID |
| `phone_number_id`, `waba_id` | none | Needed for WhatsApp sending / templates (`spring_edge.whatsapp_for(id, waba)` for another number) |
| `timeout_ms` | 30000 | Per request (or `timeout=` in seconds) |
| `max_retries` | 2 | Retries after HTTP 429 only |
| `transport` | `urllib` | Plug in your own HTTP client, proxy or test double: `callable(method, url, headers, body, timeout_ms) -> (status, headers, body)` |
| `sms_base_url`, `whatsapp_base_url` | SpringEdge | For a proxy or a test server |
| `user_agent` | none | Sent as `User-Agent` |

## Testing your code

Pass your own `transport` to return canned replies without calling SpringEdge. This repository also has a mock SpringEdge API (`node mock-server/server.mjs 8787`, Node 18+) that behaves like the real one for SMS (`http://127.0.0.1:8787/api`) and WhatsApp (`http://127.0.0.1:8787/v1`, key `test-key`, phone number ID `PNID-MOCK`, WABA ID `WABA-MOCK`).

Run the tests: `python -m unittest discover -s tests -p "test_*.py"` (shared test cases used by all SpringEdge SDKs), then with the mock running `MOCK_URL=http://127.0.0.1:8787 python tests/integration.py`.

## Support

- SpringEdge: [springedge.com](https://www.springedge.com), contact@springedge.com
- Bugs and requests: [GitHub issues](https://github.com/spring-edge/springedge-python/issues)
- Security: see [SECURITY.md](SECURITY.md)

MIT licensed. See [LICENSE](LICENSE).

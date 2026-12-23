# Changelog

## 1.0.1 (2026-12-23)

First release on PyPI (`pip install springedge`), published from GitHub Actions with PyPI trusted publishing.
Package metadata uses an SPDX licence expression (MIT). No code changes from 1.0.0.

## 1.0.0 (2026-12-21)

First release: SMS and WhatsApp in one package, on the current SpringEdge API.

- SMS: send DLT SMS (sender ID, templates, Unicode, delivery-report callback and label), message and group status, credit balance, sender IDs, templates, delivery-report parsing.
- WhatsApp: templates (filled and checked before sending), text, media, buttons, lists, location, contacts, reactions, status, templates, numbers, file upload, webhook signature check and parsing, idempotency keys.
- One error type with `kind` and a safe WhatsApp-to-SMS fallback flag. Python 3.10+, standard library only.

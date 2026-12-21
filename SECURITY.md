# Security

Please report security problems privately to **contact@springedge.com**, not in a public issue. We reply within a few working days.

How this SDK handles your API key:

- The key is only sent to SpringEdge over HTTPS: in the POST body for SMS calls and in the `apikey` header for WhatsApp calls, never in a URL.
- The key is never included in exception messages, `toString()` output or logs written by the SDK.
- Keep the key out of source code: read it from an environment variable or your secret store.
- Webhook signatures (`X-Hub-Signature-256`) are checked with a constant-time comparison. Always verify them before trusting a WhatsApp webhook.

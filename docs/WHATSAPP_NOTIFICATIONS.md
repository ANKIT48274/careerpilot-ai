# WhatsApp notifications — design (Meta Cloud API only)

Status: **design only, not implemented.** Nothing in this document is enabled by
default, and no message is ever sent without explicit per-run approval.

## Scope and hard rules

CareerPilot notifications today are local: rows in the `notification` table, a
dashboard badge, and `notify-send` when available. WhatsApp would be an
**additional outbound channel for notifications**, never for job applications.

Rules this design keeps:

1. **Official Meta WhatsApp Cloud API only.** No WhatsApp Web, no
   `web.whatsapp.com` automation, no Baileys/Puppeteer/WhatsApp4Web-style
   libraries, no unofficial gateways, no QR-code session hijacking. Those break
   Meta's terms and would put the candidate's number at risk.
2. **Notifications, not applications.** The channel can carry digests, deadline
   reminders, reply alerts and interview reminders. It cannot submit anything or
   carry resumes.
3. **Opt-in is recorded before the first send.** WhatsApp requires an opt-in
   record for business-initiated messages; CareerPilot stores it locally.
4. **Nothing is created automatically.** No phone number id, token, template or
   webhook is created by CareerPilot; the operator provisions them in Meta's
   dashboard.
5. **Approval stays human.** Sending a digest requires `--confirm SEND` (or the
   dashboard checkbox), exactly like email outreach.

## Why Cloud API and not WhatsApp Web

| Concern | Cloud API | WhatsApp Web automation |
| --- | --- | --- |
| Terms of service | Permitted, documented | Prohibited / account-ban risk |
| Session | Server token, no QR pairing | Fragile QR session, device logout |
| Message templates | Reviewed and pre-approved | None; free-form only |
| Delivery status | Webhooks (`sent`, `delivered`, `read`, `failed`) | Unreliable |
| Number safety | Business number, opt-in enforced | Personal number at risk |

The product is a single-user local tool, so the Cloud API is also simpler: one
HTTP endpoint plus one webhook path.

## Prerequisites (operator, manual)

1. Meta Business account, WhatsApp Business Account (WABA) and a phone number
   registered for the Cloud API. A test number from the Meta dashboard is enough
   for development.
2. A permanent System User access token (or a token refreshed on a schedule).
3. Two message templates approved in the chosen language, for example:
   - `careerpilot_daily_digest` — body: "{{1}} new matches, {{2}} due follow-ups,
     {{3}} replies. Open the dashboard for details."
   - `careerpilot_alert` — body: "{{1}}".
4. The recipient number in E.164 form (`+9198XXXXXXXX`) plus a stored opt-in.

## Configuration (proposed, all optional, default off)

| Variable | Purpose |
| --- | --- |
| `CAREERPILOT_WHATSAPP_ENABLED` | `true` allows the channel; default off |
| `CAREERPILOT_WHATSAPP_PHONE_ID` | Cloud API phone number id |
| `CAREERPILOT_WHATSAPP_TOKEN` | Access token (never logged, never printed) |
| `CAREERPILOT_WHATSAPP_RECIPIENT` | E.164 recipient |
| `CAREERPILOT_WHATSAPP_TEMPLATE_DIGEST` | Approved digest template name |
| `CAREERPILOT_WHATSAPP_TEMPLATE_ALERT` | Approved alert template name |
| `CAREERPILOT_WHATSAPP_TEMPLATE_LANG` | Template language code, e.g. `en` |
| `CAREERPILOT_WHATSAPP_VERIFY_TOKEN` | Webhook verification string |
| `CAREERPILOT_WHATSAPP_APP_SECRET` | App secret used to verify webhook signatures |

The token lives only in the environment, like `CAREERPILOT_SMTP_PASSWORD`. It is
never written to the database, never rendered in a template, and never echoed by
`status`/`doctor` (which report only configured/not configured).

## Message types and the 24-hour window

- **Business-initiated** messages (digest, deadline reminder) must use an
  approved template. Free-form text is rejected outside the customer service
  window.
- **User-initiated replies** (the candidate messages the business number) open a
  24-hour window in which free-form replies are allowed. CareerPilot would treat
  that as an inbound notification acknowledgment only.
- Every template parameter is data CareerPilot already stores: counts and
  short labels. No candidate contact details, no salary data, no full job
  descriptions.

## Send path (proposed)

```
report/alert event
  → notification row (channel = "whatsapp")      # always written first
  → outbound queue check (enabled? opt-in? window?)
  → template build (counts only, no PII)
  → POST https://graph.facebook.com/v21.0/{phone_id}/messages
  → store provider message id + status in notification.provider_ref
  → webhook updates delivered/read/failed
```

Failure behaviour mirrors email: a failed send leaves the local notification
intact and marks the attempt failed. It never retries automatically in a loop,
and never falls back to another channel without approval.

## Webhook (inbound, optional)

`GET /webhooks/whatsapp` echoes `hub.challenge` when `hub.verify_token` matches.
`POST /webhooks/whatsapp` verifies `X-Hub-Signature-256` as
`sha256=HMAC(app_secret, raw_body)` before parsing, then records delivery status
and inbound message ids. The route is unauthenticated by session (Meta cannot
carry a cookie) but is authenticated by signature, rate-limited, and does not
require the dashboard to be publicly exposed — a tunnel is only needed while
testing. Body size is capped and only known fields are read.

Because the dashboard binds to `127.0.0.1`, the webhook is optional. A polling
alternative (`GET /{message_id}` status checks) avoids exposing any port at all.

## Cost and rate limits

Cloud API bills per conversation, not per message. A daily digest plus a few
alerts is one to two conversations per day at most, and the free tier covers a
monthly allowance on most accounts. Rate limits are per phone number; a single
user with one digest per day is far below them. CareerPilot would still cap sends
at one digest per day and N alerts per hour.

## Testing plan (offline)

- Unit tests with `httpx.MockTransport` for the send request shape, template
  parameters, and header auth.
- Signature verification tests with a known secret and a tampered body.
- Gating tests: disabled flag, missing opt-in, unapproved template, missing
  recipient → no HTTP call at all.
- No test and no command contacts `graph.facebook.com` unless the operator
  explicitly runs a live check.

## Explicitly out of scope

- WhatsApp Web automation, QR pairing, scraping chats.
- Sending resumes, applications or attachments.
- Group messaging, broadcasts to multiple recipients, marketing templates.
- Reading the candidate's personal chats.

## Implementation order (when approved)

1. Schema v5: `whatsapp_optin` (number, opted_in_at, source) and
   `notification.provider_ref`; migration must be additive.
2. `careerpilot/notify_whatsapp.py`: template build, send, status.
3. CLI: `careerpilot notify whatsapp status`, `careerpilot notify whatsapp test
   --confirm SEND`, digest hook in `reports daily`.
4. Dashboard: channel state on `/automation`, nothing that sends silently.
5. Webhook route behind the signature check.

# WhatsApp integration (official Cloud API only)

Checked on **2026-11-18**.

## Verdict

| Fact | Value |
| --- | --- |
| Transport | Meta WhatsApp Business **Cloud API** (`graph.facebook.com`) |
| Message type | pre-approved **template** only |
| Web automation / QR pairing | **not implemented and not supported** |
| Personal WhatsApp as a sender | **not possible** through this API |
| Status on this machine | code complete, **not connected** (no Meta app, no token, no template) |
| Live test | never performed |

Check it:

```bash
careerpilot notify whatsapp status
careerpilot connections
```

## What the code does

`careerpilot/whatsapp.py`:

- reads `CAREERPILOT_WHATSAPP_*` environment variables;
- is disabled unless `CAREERPILOT_WHATSAPP_ENABLED=true`;
- builds a template payload (`messaging_product`, `to`, `template.name`,
  `language.code`, body components);
- requires the literal confirmation `SEND` before a POST;
- reports missing configuration instead of guessing;
- never opens a browser, a QR code or a websocket.

## Why there is no personal-WhatsApp option

WhatsApp Web is a user interface, not an API. Automating it requires a paired
session and violates Meta's terms. A personal number can only be a
**recipient** of Cloud API templates, and only where Meta's opt-in rules are
met. There is no supported way for a personal account to act as an automated
sender.

## Setup (only if you want notifications)

1. Create a Meta developer app: https://developers.facebook.com/apps/
2. Add the **WhatsApp** product.
3. Create or link a Meta Business account and a WhatsApp Business Account
   (WABA).
4. Register a phone number. A number already used on the WhatsApp consumer app
   must be deleted from that app first; a fresh number or a business number is
   the normal path.
5. Note the **Phone Number ID** and generate a **permanent access token**
   (System User token) for the app.
6. Create and submit message templates. Notifications need two:
   - a daily digest template,
   - a single-job alert template.
   Templates: https://developers.facebook.com/docs/whatsapp/business-management-api/message-templates
7. Set the variables in `~/careerpilot-ai/.env`:

   ```
   CAREERPILOT_WHATSAPP_ENABLED=true
   CAREERPILOT_WHATSAPP_PHONE_ID=<phone number id>
   CAREERPILOT_WHATSAPP_TOKEN=<permanent token>
   CAREERPILOT_WHATSAPP_RECIPIENT=91XXXXXXXXXX
   CAREERPILOT_WHATSAPP_TEMPLATE_DIGEST=<approved digest template name>
   CAREERPILOT_WHATSAPP_TEMPLATE_ALERT=<approved alert template name>
   CAREERPILOT_WHATSAPP_TEMPLATE_LANG=en
   ```

8. Verify configuration without sending:

   ```bash
   careerpilot notify whatsapp status
   ```

9. Send one controlled test only when you are ready:

   ```bash
   careerpilot notify whatsapp send --kind alert --confirm SEND
   ```

Until steps 1–7 are finished, leave `CAREERPILOT_WHATSAPP_ENABLED` unset. The
dashboard and email reports work without WhatsApp.

## Opt-in and compliance

- The recipient must have opted in to receive business messages.
- Only approved template text may be sent; free-form text is rejected by Meta
  outside a 24-hour customer-service window.
- Do not use this channel for bulk messaging or cold outreach.
- Delivery failures and template rejections are surfaced, not hidden.

## Official links

- WhatsApp Cloud API: https://developers.facebook.com/docs/whatsapp/cloud-api
- Message templates: https://developers.facebook.com/docs/whatsapp/business-management-api/message-templates
- Business policy: https://business.whatsapp.com/policy
- Meta app dashboard: https://developers.facebook.com/apps/

# WhatsApp Web notifier (local, unofficial)

This is the second WhatsApp path in CareerPilot, separate from the Meta Cloud API
in `docs/WHATSAPP_INTEGRATION.md`.

| | Meta Cloud API | WhatsApp Web (this doc) |
| --- | --- | --- |
| Setup | Meta app, phone number, approved templates | scan one QR code |
| Cost | free tier, then per conversation | free |
| Recipient | any number that opted in | **your own number only** |
| Transport | official Graph API | browser automation of `web.whatsapp.com` |
| Status | supported, off until configured | opt-in, off by default |

## What it does

Sends one plain-text message a day to the number in
`CAREERPILOT_WHATSAPP_WEB_NUMBER`. The message is a small job board:

* how many new and active jobs there are, and how many were auto-applied today;
* every auto-applied job with the recruiter email as a `mailto:` link;
* the candidate's focus roles (junior pentest, VAPT, AI security — internships
  first) before the rest, and never dropped for a low score;
* every job that publishes an application email, as a `mailto:` link with the
  subject already filled in;
* every other cyber-relevant job with the company / LinkedIn / Naukri link so it
  can be opened and applied to by hand;
* jobs with no usable link, listed by company and title.

No attachments, no media, no replies, no other chats. A long message is split
into numbered parts of at most 2,500 characters (`(1/6)`, `(2/6)`, ...) because
WhatsApp Web silently drops one very large paste. Each part is verified in the
thread right after sending; if a part never appears the command fails instead of
reporting a false success.

## Setup (one time)

```bash
# 1. put your own number (country code, digits only) in .env
CAREERPILOT_WHATSAPP_WEB_NUMBER=91XXXXXXXXXX

# 2. open WhatsApp Web and scan the QR with your phone
python3 scripts/careerpilot notify whatsapp-web login

# 3. check the session
python3 scripts/careerpilot notify whatsapp-web status

# 4. send today's summary once
python3 scripts/careerpilot notify whatsapp-web send --confirm SEND
```

The browser profile lives at `~/.local/share/careerpilot/whatsapp-web` and is
mode `0700`-style private; the login marker file is `0600`.

The sender uses the installed **Google Chrome** (`channel="chrome"`) because
WhatsApp Web refuses the bundled Chromium build. If Chrome is missing it falls
back to Chromium and the send will fail loudly.

## Daily run

`config/settings.yaml`:

```yaml
notifications:
  whatsapp_web: true
```

The daily scheduler then sends the summary after the report is written. If the
session has expired, the step reports `error` on the run and the rest of the run
continues.

## Honest limitations

- WhatsApp's terms do not cover browser automation. A personal account used this
  way can be restricted, especially if it messages many people. This module only
  ever messages the configured number, which keeps the volume at one message a
  day.
- The session can expire (phone offline, WhatsApp Web logout, password change).
  `notify whatsapp-web status` shows `logged in` or not; re-run `login`.
- The page layout can change and break the selectors. The sender fails loudly
  with a reason instead of pretending it sent.
- If you want a supported, ban-free channel, use the Meta Cloud API path or the
  email digest.

## Privacy

The message contains company names, job titles, scores and locations — the same
data already in the dashboard and the daily report. It never contains contact
details, tokens or file paths.

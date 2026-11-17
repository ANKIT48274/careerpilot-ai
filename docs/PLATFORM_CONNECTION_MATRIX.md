# Platform connection matrix

Checked against the code in this repository and the official documentation on
**2026-11-17 / 2026-11-18**. The machine-readable version of this table is:

```bash
careerpilot connections --json      # or /api/connections with the dashboard open
```

## What the five columns mean

| Column | Meaning | How it is proven |
| --- | --- | --- |
| Implemented | Code exists and is covered by an offline test | `pytest` |
| Configured | Local configuration/credentials are present | config files, env vars, `CAREERPILOT_*` |
| Connected | A real account link or live endpoint answered | token file, HTTP response, CLI probe |
| Authorized | The provider granted the required permission | OAuth scope list, partner approval |
| Live tested | A real, permitted call succeeded and was recorded | scan history, sync timestamp |

`IMPLEMENTED` alone is never reported as connected. This is enforced by
`careerpilot/connections.py` and by `tests/test_connections.py`.

A stored failure withdraws the claim: if a source's last recorded run has
`health_status = error`, the row drops out of `LIVE_TESTED` and shows the error,
even though the pipeline itself was verified at build time.

Status vocabulary: `LIVE_TESTED`, `AUTHORIZED`, `CONNECTED`, `CONFIGURED`,
`IMPLEMENTED`, `PARTIALLY_AVAILABLE`, `BLOCKED`, `NOT_AVAILABLE`.

## Job discovery sources

| Platform | Method used | Status | Apply route | Notes |
| --- | --- | --- | --- | --- |
| Greenhouse boards | Public board API | LIVE_TESTED | Employer form (manual submit) | 16 boards configured |
| Lever postings | Public postings API | LIVE_TESTED | Employer form (manual submit) | 3 boards configured |
| Ashby job boards | Public posting API | LIVE_TESTED | Employer form (manual submit) | 1 board configured |
| Company career pages | HTML + JSON-LD on the official page | LIVE_TESTED | Employer form (manual submit) | 3 pages configured, robots-aware |
| Candidate RSS/Atom feeds | Feed polling | LIVE_TESTED\* | n/a | Candidate supplies the feed URL. No feed is configured right now, so the row currently reads PARTIALLY_AVAILABLE with the last error |
| Candidate-supplied job link | Public page fetch + JSON-LD | LIVE_TESTED | n/a | Restricted hosts refused |
| LinkedIn | Alert-email import + manual URL | PARTIALLY_AVAILABLE | Portal (manual) | No public job API; scraping not used |
| Naukri | Alert-email import + manual URL | PARTIALLY_AVAILABLE | Portal (manual) | Login required; automation not permitted |
| Indeed India | Alert-email import + manual URL | PARTIALLY_AVAILABLE | Portal (manual) | Restricted automated access |
| Foundit | Alert-email import + manual URL | PARTIALLY_AVAILABLE | Portal (manual) | Session required |
| Hirist | Alert-email import + manual URL | PARTIALLY_AVAILABLE | Portal (manual) | Account required |
| TimesJobs | Alert-email import + manual URL | PARTIALLY_AVAILABLE | Portal (manual) | Account required |
| Freshersworld | Alert-email import + manual URL | PARTIALLY_AVAILABLE | Portal (manual) | Account required |
| Instahyre | Manual URL import | PARTIALLY_AVAILABLE | Portal (manual) | No alert API |
| Cutshort | Manual URL import | PARTIALLY_AVAILABLE | Portal (manual) | No alert API |
| iimjobs | Manual URL import | PARTIALLY_AVAILABLE | Portal (manual) | No alert API |
| Apna | Manual URL import | PARTIALLY_AVAILABLE | Portal (manual) | App-first portal |
| Wellfound | Manual URL import | PARTIALLY_AVAILABLE | Portal (manual) | No alert API |
| Workday-hosted sites | Manual URL / candidate action | PARTIALLY_AVAILABLE | Employer form (manual submit) | No public job API is used |
| Gmail job alerts | Gmail API, read-only | PARTIALLY_AVAILABLE | n/a | Code complete; account not connected |

## Services

| Service | Method | Status | What is missing |
| --- | --- | --- | --- |
| Gmail | OAuth 2.0 installed-app flow, PKCE, loopback | PARTIALLY_AVAILABLE | Desktop client JSON + account consent |
| Resume Harness | Documented `rh.py` CLI | LIVE_TESTED (probe) | Resume text is authored in the harness |
| WhatsApp | Meta Cloud API, approved templates | PARTIALLY_AVAILABLE | Meta app, WABA, phone id, token, template, opt-in |
| Daily scheduler | systemd user timer | PARTIALLY_AVAILABLE | `ENABLE SCHEDULER` not typed; scheduler is off by design |

## Official documentation checked

| Platform | Official entry point |
| --- | --- |
| Greenhouse job board API | https://developers.greenhouse.io/job-board.html |
| Lever postings API | https://hire.lever.co/developer/documentation |
| Ashby public API | https://developers.ashbyhq.com/ |
| LinkedIn developer platform | https://developer.linkedin.com/ |
| LinkedIn job posting API (partner) | https://learn.microsoft.com/en-us/linkedin/talent/job-postings |
| Naukri | https://www.naukri.com/ |
| Indeed developer docs | https://docs.indeed.com/ |
| Foundit | https://www.foundit.in/ |
| Instahyre | https://www.instahyre.com/ |
| Cutshort | https://cutshort.io/ |
| Hirist | https://www.hirist.tech/ |
| iimjobs | https://www.iimjobs.com/ |
| TimesJobs | https://www.timesjobs.com/ |
| Freshersworld | https://www.freshersworld.com/ |
| Apna | https://apna.co/ |
| Wellfound | https://wellfound.com/ |
| Workday | https://www.workday.com/ |
| Gmail API | https://developers.google.com/gmail/api |
| Gmail scopes | https://developers.google.com/identity/protocols/oauth2/scopes#gmail |
| Google Cloud console | https://console.cloud.google.com/ |
| OAuth verification | https://support.google.com/cloud/answer/9110914 |
| WhatsApp Cloud API | https://developers.facebook.com/docs/whatsapp/cloud-api |
| WhatsApp templates | https://developers.facebook.com/docs/whatsapp/business-management-api/message-templates |
| Meta app dashboard | https://developers.facebook.com/apps/ |

## What is deliberately not attempted

- Scraping LinkedIn, Naukri, Indeed or any portal that forbids automated access.
- Logging in with, or storing, a candidate password, OTP or session cookie.
- Reverse-engineering a private/undocumented API.
- Sending LinkedIn or Naukri messages through browser automation.
- Submitting an ATS application on the candidate's behalf without an
  authorized candidate-facing submission API.
- Any WhatsApp Web / QR-pairing transport.

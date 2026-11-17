# Indeed India integration

Checked on **2026-11-18**.

## Verdict

| Capability | Available | How |
| --- | --- | --- |
| Job-alert email import | yes (after Gmail is connected) | Gmail read-only alert ingestion |
| Manual job URL import | yes | `careerpilot jobs add --url ...` |
| Alert parsing (title, company, location) | yes | `careerpilot/gmail/alert_parse.py` |
| Published application email extraction | yes | `careerpilot email-routes scan` |
| Matching, resume packet, tracker | yes | normal pipeline |
| Indeed job search API | **no** | publisher/partner access only; not available here |
| Direct application submission | **no** | candidate action on Indeed or the employer site |
| Indeed messaging | **no** | not attempted |

## Why there is no Indeed API integration

Indeed's developer programme (https://docs.indeed.com/) is aimed at publishers,
ATS partners and employers. Job data is licensed, and automated access outside
those agreements is restricted. CareerPilot does not pretend that a public
listing page equals an API, and it does not use browser automation or session
cookies.

## Supported workflow

### 1. Create the alert

On Indeed India, create job alerts for your searches and have them delivered to
the Gmail address connected to CareerPilot.

### 2. Import

```bash
careerpilot gmail alerts --dry-run
careerpilot gmail alerts
```

Each listing becomes a job with `source_platform = indeed`. The Indeed link is
stored as the manual apply route. The stored description is the alert excerpt
and is clearly labelled as partial.

Indeed alert emails often use opaque redirect links
(`https://in.indeed.com/rc/clk?...` or `viewjob?jk=...`). The parser recognises
those link shapes as job links and keeps the exact URL that the email
contained.

### 3. Apply

Indeed frequently hosts an employer's own form. Two honest cases:

- **Employer form inside Indeed:** open the stored URL and submit on Indeed.
- **Employer redirect:** use the official application URL, prepare the
  documents from the application packet, and submit on the employer site.

CareerPilot records `APPLIED` only after you confirm the submission. Opening a
page is not an application.

### 4. Manual import

```bash
careerpilot jobs add --url "https://in.indeed.com/viewjob?jk=..."
```

The page is not fetched; the job is stored for analysis, and the route is
manual.

## What cannot be automated

- Searching Indeed job listings with an API.
- Applying on Indeed without your action.
- Bypassing Indeed's vendor/tool requirements.
- Messaging recruiters through Indeed.

## Official links

- Indeed developer documentation: https://docs.indeed.com/
- Indeed India: https://in.indeed.com/
- Indeed terms of service: https://www.indeed.com/legal

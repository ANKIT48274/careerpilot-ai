# LinkedIn integration

Checked on **2026-11-18**.

## Verdict

| Capability | Available | How |
| --- | --- | --- |
| Job-alert email import | yes (after Gmail is connected) | Gmail read-only alert ingestion |
| Hiring-post import from a URL you supply | yes | `careerpilot posts parse/import` |
| Hiring-post text analysis | yes | `careerpilot posts parse` |
| Published application email extraction | yes | `careerpilot email-routes scan` |
| Job matching and resume packet | yes | normal pipeline |
| Recruiter message draft | yes (manual send) | `careerpilot outreach draft ... linkedin_note` |
| Job search API | **no** | no public candidate API |
| Profile / connection automation | **no** | not attempted |
| Messaging automation | **no** | not attempted |

## Why there is no automated LinkedIn search

LinkedIn's developer platform (https://developer.linkedin.com/) exposes
marketing, talent and partner products. Job search, job applications and
member messaging are either partner-gated or explicitly not offered to
individual developers. Assuming that basic profile permissions include jobs or
messaging would be wrong, and scraping or reusing a browser session is
prohibited by LinkedIn's terms. CareerPilot therefore uses only the paths
below.

## Supported workflow

### 1. Alert-email ingestion

1. On LinkedIn, turn on job-alert emails for your searches (they go to your
   Gmail address).
2. Connect Gmail (see `docs/GMAIL_SETUP_AND_VERIFICATION.md`).
3. Run:

   ```bash
   careerpilot gmail alerts --dry-run     # show what would be imported
   careerpilot gmail alerts               # import
   ```

Each alert is parsed for title, company and location. Jobs are stored with
`source_platform = linkedin` and the LinkedIn URL as a **manual** apply route.
Unparseable links are reported as manual actions instead of becoming invented
jobs.

### 2. Hiring-post import

When a recruiter posts "Hiring VAPT Intern ... send your CV to
careers@company.com", copy the post URL or the post text:

```bash
careerpilot posts parse --text "<post text>"          # show extracted facts
careerpilot posts import --url <linkedin post url>    # store it as a job
```

The parser extracts company, title, location, employment type, skills, the
published email, and the exact instruction. An address only becomes an
application route when the post explicitly asks candidates to send a
resume/CV/application to it. Support and sales addresses are rejected.

### 3. Application

The apply route is the LinkedIn posting itself (manual). If a verified
published email exists, the approval-gated email workflow can prepare a draft
with the tailored resume attached.

### 4. Recruiter messages

CareerPilot can draft a recruiter note or connection request and save the
public profile URL, but it never sends through LinkedIn:

```bash
careerpilot outreach draft <application-id> linkedin_note --name "Recruiter"
careerpilot outreach export <draft-id>       # copy/paste into LinkedIn yourself
```

## Search terms covered

The role taxonomy in `config/roles.yaml` covers 62 titles across 7 families,
including the hiring-post phrases you listed (VAPT Intern, Penetration Tester,
SOC Analyst L1, AI Red Team, Security Research Intern, and so on). They are
used for parsing and matching; they are not used to query LinkedIn directly.

## What cannot be automated

- Searching LinkedIn jobs.
- Applying through LinkedIn Easy Apply.
- Sending connection requests or InMails.
- Reading a profile that is not public.
- Any use of your session cookie or browser automation.

## Official links

- LinkedIn developer platform: https://developer.linkedin.com/
- LinkedIn job posting API (partner): https://learn.microsoft.com/en-us/linkedin/talent/job-postings
- LinkedIn user agreement: https://www.linkedin.com/legal/user-agreement

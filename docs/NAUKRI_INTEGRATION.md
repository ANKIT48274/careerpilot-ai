# Naukri integration

Checked on **2026-11-18**.

## Verdict

| Capability | Available | How |
| --- | --- | --- |
| Job-alert email import | yes (after Gmail is connected) | Gmail read-only alert ingestion |
| Manual job URL import | yes | `careerpilot jobs add --url ...` |
| Alert body parsing (title, company, location) | yes | `careerpilot/gmail/alert_parse.py` |
| Published application email extraction | yes | `careerpilot email-routes scan` |
| Matching, resume packet, tracker | yes | normal pipeline |
| Application submission through Naukri | **no** | candidate action on the portal |
| Naukri Neo profile automation | **no** | not attempted |
| Recruiter messaging | **no** | not attempted |

## Why there is no Naukri API integration

Naukri is a login-gated job portal. It does not publish a candidate-facing job
search or application API. Its recruiter products are for employers, not for a
candidate's own automation, and scraping the site or storing a session cookie
would violate its terms. CareerPilot therefore treats Naukri as an
**alert-email + manual** source.

No Naukri password, OTP, session cookie or browser session is ever collected.

## Supported workflow

### 1. Create the alert

On https://www.naukri.com/ create job alerts for the roles and locations you
want. Point them at the Gmail address you will connect to CareerPilot.

### 2. Import

```bash
careerpilot gmail alerts --dry-run
careerpilot gmail alerts
```

The importer:

- keeps the subject, sender, date and a bounded excerpt (500 characters);
- parses each listing block into title + company + location (and employment
  type when the alert states it);
- stores the job with `source_platform = naukri` and the Naukri URL as a
  **manual** apply route;
- marks the job as a partial listing, because an alert email is a summary, not
  the full description;
- never fetches the Naukri page.

Anything that cannot be parsed confidently stays a manual action, so no company
or title is invented.

### 3. Apply

Open the stored Naukri URL and apply on the portal. CareerPilot can still:

- analyse the job and score it against the verified profile;
- prepare the application packet and, if the posting publishes an application
  address, a resume-tethered email draft;
- track the status after you confirm you applied.

### 4. Manual import

If you copy a Naukri posting's details, use:

```bash
careerpilot jobs add --url "https://www.naukri.com/job-listings-..."
```

Restricted hosts are recognised: the URL is stored, the page is not fetched,
and the manual route is recorded. Text that you paste yourself is accepted.

## What cannot be automated

- Searching Naukri job listings.
- Logging into Naukri Neo.
- Submitting an application on Naukri.
- Messaging recruiters on Naukri.
- Downloading or reusing a Naukri session.

## Official links

- Naukri: https://www.naukri.com/
- Naukri recruiter products (employer side): https://www.naukri.com/recruiters
- Naukri terms of use: https://www.naukri.com/terms

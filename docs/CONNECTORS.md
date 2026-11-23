# Connectors

CareerPilot uses public, documented endpoints only. No login automation, no
CAPTCHA bypass, no scraping of restricted platforms, and no mass requests.

## Supported connectors

| Kind | Endpoint pattern | Authentication | Notes |
| --- | --- | --- | --- |
| `greenhouse` | `https://boards-api.greenhouse.io/v1/boards/{token}/jobs` + job detail | None | Public board API |
| `lever` | `https://api.lever.co/v0/postings/{token}?mode=json` | None | Public postings API |
| `ashby` | `https://api.ashbyhq.com/posting-api/job-board/{token}` | None | Large payloads (OpenAI ~14 MB) |
| `workable` | `https://jobs.workable.com/api/v1/jobs?query=..&location=India` | None | Keyword search, 20 per page, `nextPageToken` |
| `careers_page` | Official company careers HTML | None | JSON-LD `JobPosting` first, anchor fallback |
| `feed` | Candidate-supplied RSS/Atom alert URL | User-provided private URL | Permission-based |
| `manual` | Pasted public job URL or structured file | None | Restricted hosts refused |

All requests are validated by the SSRF guard (`careerpilot/urls.py`): HTTP(S)
only, no credentials in the URL, standard ports only, private/link-local/
loopback/metadata addresses rejected, DNS re-checked on resolution. Responses
are size-capped and time-limited.

### Workable keyword search

Workable publishes the application form on its own board, so a job found here
needs no company token and its `application_url` can be driven by
`careerpilot apply ats`. The API rejects `limit` above 20 (`{"limit":"Must be
less than or equal to 20"}`) and paginates with `nextPageToken`; the connector
walks up to three pages per keyword. Enabled with `search.workable_search`.

## Verified boards (2026-11-17, extended 2026-11-23)

These boards were reachable and returned listings during the build:

- **Greenhouse:** Cloudflare, Datadog, Okta, Zscaler, CloudSEK, Druva,
  Netskope, SafeBreach, Elastic, GitLab, MongoDB, Databricks, Bitwarden,
  Tailscale, Sumo Logic, Axonius, Wiz, Chainguard, Rubrik, Tenable, Abnormal
  Security, BeyondTrust, Bishop Fox, Dragos, Huntress.
- **Lever:** Gopuff, CRED, Meesho.
- **Ashby:** OpenAI, Perplexity AI.
- **Official careers pages:** TAC Security, Sequretek, Persistent Systems.

Every board above was re-checked with `careerpilot sources test` on 2026-11-23
and returned live listing counts.

Broken careers pages were removed rather than left noisy: Quick Heal (HTTP 404),
LTIMindtree (HTTP 406), Indusface (HTTP 406). Add them back only after verifying
a working public endpoint.

## Alert feeds (2026-11-23)

Public RSS feeds registered and scanned:

- Remotive — cybersecurity category.
- Jobicy — India region.
- We Work Remotely — DevOps/SysAdmin category.

Feed entries still pass the normal title, experience and location filters before
they are stored.

## Health checks

```bash
python3 scripts/careerpilot sources list
python3 scripts/careerpilot sources test
python3 scripts/careerpilot sources test --kind greenhouse
```

`scan_history` records per-source started/finished time, counts, errors, and
duration. The daily report includes source errors.

## Discovery filters

A posting is kept only when all of these hold:

1. **Title gate.** The title must share a meaningful token with one of the nine
   target roles (word-boundary match) and must not contain an exclusion token
   such as `director`, `manager`, `principal`, `staff`, `architect`, `sales`,
   `marketing`, `hardware`, or `mechanical`.
2. **Experience.** A stated requirement above three years is skipped. Fresher,
   junior, entry-level, and 1–3 year roles are accepted.
3. **Location.** Onsite/hybrid roles must be in India or a preferred Indian
   city. Remote roles restricted to another country are skipped. Unclear
   locations are kept and flagged for verification.

Salary is recorded only when published. No filter is applied to salary.

## Deduplication

`dedupe.py` checks, in order:

1. Exact `dedupe_key` (canonical URL or source identity).
2. Canonically identical official URL (tracking parameters removed).
3. Company + normalised title + location + description similarity.

Duplicates merge into the existing job and update `last_verified_at` rather than
creating a second record.

## Restricted platforms

The URL importer refuses these hosts and tells the user what to do instead:

- LinkedIn — no public job API; scraping/login automation not permitted.
- Naukri — requires login; use job-alert email ingestion or manual import.
- Indeed — automated access restricted; use alert emails or manual import.
- Foundit, Instahyre, Cutshort, Wellfound — account-gated; use manual import.

## Feed ingestion

The user subscribes to a job alert on a platform and gives CareerPilot the
private feed URL. `FeedConnector` parses RSS/Atom with `feedparser`, derives the
company from the entry source or title, and stores the link as the official URL.
Feeds are never crawled beyond the supplied URL.

```bash
# Preferred: add the feed through the dashboard, or import a feed entry manually
python3 scripts/careerpilot jobs import --url "https://example.com/job/123"
```

## Manual import

Two forms:

```bash
python3 scripts/careerpilot jobs import --url "https://boards.greenhouse.io/acme/jobs/1"
python3 scripts/careerpilot jobs import --file job.json
```

A JSON file must contain at least `company_name`, `title`, and `description`;
`location`, `official_url`, `application_url`, `published_date`,
`employment_type`, and `salary_text` are optional.

Restricted hosts are refused before any request is made.

## Anti-abuse rules

- One request at a time per source; retries with backoff.
- `max_jobs_per_source` bounds each board.
- Research is limited by `max_pages_per_company`.
- Recruiter discovery is limited by `max_contacts_per_job`.
- No crawling of paginated search results on restricted platforms.
- Job descriptions are sanitised; instruction-like text is flagged and never
  executed.

## Per-source capability matrix

This page describes the connectors. For the full, honest picture of every source
CareerPilot knows about — what is automated, what is read-only, what needs a
manual action and what is not attempted — see [SOURCES.md](SOURCES.md) or run:

```bash
python3 scripts/careerpilot sources matrix
```

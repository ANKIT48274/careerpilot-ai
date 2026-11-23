# Source coverage

CareerPilot AI searches **India only**: every state and union territory, plus
India-eligible remote roles. There is no salary filter, no country filter other
than India, and internships are first-class employment types.

This page states exactly what is automated, what is read-only, what needs a
manual action, and what is not attempted at all. `python3 scripts/careerpilot
sources matrix` prints the same data from `careerpilot/source_matrix.py`.

## Legend

| Column | Meaning |
| --- | --- |
| Discovery | How a listing reaches CareerPilot |
| Integration | `automated` (fetched by a connector), `alert` (Gmail job-alert ingestion), `manual` (candidate pastes a link or text) |
| Apply | Whether CareerPilot can submit an application itself |
| Auth | Credentials CareerPilot stores. Every entry is `none` or "never stored" |

## Matrix

| Source | Region | Discovery | Integration | Alert | Apply | Messaging | Auth |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Greenhouse boards | Global, India roles included | Public board API | automated | — | Employer form (manual) | No | none |
| Lever postings | Global, India roles included | Public postings API | automated | — | Employer form (manual) | No | none |
| Ashby job boards | Global, India roles included | Public posting API | automated | — | Employer form (manual) | No | none |
| Company career pages | India + global | HTML / JSON-LD on official pages | automated | — | Employer form (manual) | No | none |
| Naukri | India | Job-alert emails, candidate exports, official pages | alert/manual | Yes | Portal (manual) | No | Never stored |
| LinkedIn | India + global | Job-alert emails, candidate links, Composio MCP reads | alert/manual + Composio read-only | Yes | Candidate submits on LinkedIn | No | LinkedIn OAuth through Composio (authorized 2026-11-18; agent-assisted) |
| Indeed India | India | Job-alert emails, candidate links | alert/manual | Yes | Portal (manual) | No | Never stored |
| Foundit | India | Job-alert emails, candidate links | alert/manual | Yes | Portal (manual) | No | Never stored |
| Instahyre | India | Candidate links | manual | — | Portal (manual) | No | Never stored |
| Cutshort | India | Candidate links | manual | — | Portal (manual) | No | Never stored |
| Hirist | India (tech) | Candidate links, alert emails | alert/manual | Yes | Portal (manual) | No | Never stored |
| iimjobs | India | Candidate links | manual | — | Portal (manual) | No | Never stored |
| TimesJobs | India | Candidate links, alert emails | alert/manual | Yes | Portal (manual) | No | Never stored |
| Freshersworld | India (entry level) | Candidate links, alert emails | alert/manual | Yes | Portal (manual) | No | Never stored |
| Apna | India | Candidate links | manual | — | Portal (manual) | No | Never stored |
| Wellfound | India + global | Candidate links | manual | — | Portal (manual) | No | Never stored |
| Workday career sites | India + global | Candidate links | manual | — | Employer form (manual) | No | none |
| Gmail job alerts | India | Gmail read-only search, link extraction | alert | Yes | n/a | No | Google OAuth (read-only) |
| RSS/Atom feeds | any | Feed polling | automated | Yes | n/a | No | none |
| Candidate job links | any | URL fetch with JSON-LD parsing | manual | — | n/a | No | none |

Live-verified on **2026-11-17**: Greenhouse (19 boards), Lever (3), Ashby (1),
public feeds and the manual importer. **2026-11-18**: Naukri alert ingestion
against 16 real alert emails (93 postings, 47 unique jobs, second run 0 new), and
a read-only dry run of Naukri notification sync against the connected Gmail
account (marketing digests classified as unknown, no application changed).
Every other row is implemented at the capability level described, not
live-verified against the portal.

### RSS/Atom feed registry (checked 2026-11-18)

The registry is intentionally **empty**. No official Indian recruitment feed
was found that is both public and documented, so none was invented or added:

- `employmentnews.gov.in` publishes HTML, not RSS/Atom (`/rss.xml` returns 404);
- `ncs.gov.in` is a JavaScript application with no public feed endpoint;
- `india.gov.in` has no jobs RSS feed;
- LinkedIn, Naukri and Indeed expose no public job-search RSS feed; their
  official job APIs are partner/employer-only.

The empty registry is reported as `not_configured`, not as a failed fetch. A
blank or whitespace-only URL is rejected before any network call, and no feed
record is created. To add a *private* alert feed you already subscribe to:

```bash
careerpilot sources feed add --name "My alert" --url "https://example.org/private/feed.xml"
careerpilot sources feed test <feed-id>
careerpilot sources feed scan <feed-id> --dry-run
```

Feeds are polled only after you supply the URL; they are never scraped from a
portal.

### Naukri account integration (checked 2026-11-18)

Naukri has **no public candidate API, no candidate OAuth flow and no documented
self-service account export**. The only official API is an employer-side,
paid partner key issued by a Naukri account manager for publishing jobs (the
Workable integration help page documents the key request); nothing in it can be
used by a candidate. The Naukri FAQ and privacy pages were located, but their
automated fetch returns HTTP 403; the conclusion rests on the absence of any
documented candidate API and on the employer-only integration documentation, not
on an invented endpoint. Third-party "Naukri APIs" found in search are scrapers
and are not used. `careerpilot naukri status` prints this conclusion plus what is
locally supported.

Because no API exists, the integration is built from functions that stay inside
Naukri's own terms:

| Function | Command | What actually happens |
| --- | --- | --- |
| Official page access | `naukri open [account\|applications\|alerts\|profile]` | Opens the official page in the candidate's browser. CareerPilot never requests it. |
| Profile export import | `naukri import-profile --file P --confirm IMPORT` | Parses a JSON/text/HTML/PDF export the candidate saved. Labelled values only; passwords, OTPs, cookies, tokens and session fields are dropped. Stored privately; values are never printed. |
| Application-history import | `naukri import-applications --file P --confirm IMPORT [--dry-run] [--assume-applied]` | Reads CSV, TSV, JSON or a saved HTML table, matches each row to a stored Naukri job by job id, URL, then company + designation, and records the reported status as evidence. A row with no status and no applied date is skipped unless the candidate explicitly passes `--assume-applied`. A missing job is only created when the row has a real Naukri link or job id. |
| Full job description | `naukri jd --job-id/--job-ref ... --file/--text ... --confirm IMPORT` | Verifies company, designation, location and job id inside the supplied document, then replaces the alert excerpt, re-extracts requirements and re-scores the match. A document that still contains an alert marker is refused. |
| Status notifications | `gmail naukri-status [--dry-run]` | Reads only Naukri notification mail, classifies submitted/viewed/shortlisted/assessment/interview/rejected/unknown, and updates an application only when the message states the signal and exactly one application matches. The same Gmail message is applied once. |
| Apply / Easy Apply prep | `naukri prepare JOB_ID [--resume]` | Creates the application record, stores the checklist and truthful answer outlines, keeps the official URL, and marks submission as the candidate's own action. `--resume` also prepares the Resume Harness packet. |
| Outcome recording | `naukri record APPLICATION_ID --status APPLIED --evidence "..."` | Records the result the candidate completed. `APPLIED` is refused without submission evidence. |

Application status signals map onto the existing tracker: a status only moves
forward where the lifecycle allows it; anything else (for example "recruiter
viewed", "assessment invited", or a shortlist after an application was already
submitted) is kept as an evidence event instead of being forced into a status.
Bulk marketing digests ("jobs matching your search", "check out jobs", "✉️ Job")
are never treated as application evidence.

### Naukri alert emails (checked 2026-11-18)

Naukri discovery is alert-email only. The candidate creates the alerts in their
own Naukri account; CareerPilot reads the resulting mail through the existing
Gmail read-only connection (`from:(naukri …)` is part of the default alert
query). No login, OTP, cookie, browser automation or portal fetch is involved.

A Naukri card in the mail is a fixed layout: the title sits above the posting
link, then the company, an AmbitionBox review link and rating, the location, and
the same posting link again. CareerPilot reads exactly that:

| Field | Source in the alert | When it is absent |
| --- | --- | --- |
| Title | line above the posting link | listing is kept out of the job table |
| Company | first non-link line below the link | listing stays a manual action |
| Location | line after the company/rating block | listing stays a manual action |
| Experience | `Experience: …` label, else the `N-to-M-years` range Naukri puts in the posting URL | left empty |
| Salary | `Salary: …` label | left empty (many cards publish none) |
| Published date | `Posted: 2 days ago` / `today` label, converted from that literal label only | left empty |
| Original URL | the posting link, including its Naukri tracking parameters | — |
| Naukri job id | the numeric id at the end of the posting URL | — |
| Employment type | only words the card actually shows (intern, walk-in, fresher, …) | left empty |

The description is always stored as a **partial excerpt** with a marker, because
the alert does not contain the full posting. `naukri jd` (or `jobs update
JOB_ID --file`) replaces it with the real text once the candidate has it; until
then the job cannot pass the `full_jd` send gate.

Duplicates: a posting is identified by its URL path (Naukri repeats the same
card with different `xp` tracking parameters), then by title + company, then by
the canonical URL dedupe key. Re-running the same sync over 16 real alert mails
imported 0 new jobs and reported 93 duplicates, with the job count unchanged.
Re-importing also refreshes a stored alert stub when the parser now finds more
of the same card; a candidate-supplied full description is never overwritten.

## LinkedIn through Composio MCP (checked 2026-11-18)

The OpenCode agent can use Composio's LinkedIn toolkit through MCP. The Python
backend has its own read-only link: the workspace consumer key (`ck_...`) over
the same MCP endpoint, or a project key (`ak_...`) over REST, with a 16-tool
allow-list. The real catalogue has
**29 tools, 16 read and 13 write**. Read tools cover identity, member/company
profile, one post by URN, reactions, media metadata and Marketing API targeting
lookups. There is **no job search, no job details, no messaging and no
application tool**.

LinkedIn OAuth was authorized on 2026-11-18. `LINKEDIN_WHO_AM_I` and
`LINKEDIN_GET_MY_INFO` are live-tested. `LINKEDIN_GET_POST_CONTENT` returns
`403 Forbidden` (LinkedIn restricts member-post reads to approved partners), and
the separate paid `job_search` toolkit is out of credits, so post and job rows
are `BLOCKED` with their exact errors rather than `AUTHORIZED`.

`careerpilot linkedin status` reports nine independent states, from the Composio
server and LinkedIn OAuth down to each capability. `record-catalog`,
`record-connection` and `record-live-test` accept only sanitised, agent-verified
facts; a tool classified `write`, a tool outside the catalogue, or a success
without evidence is refused. A recorded failure is kept and shown as `BLOCKED`.
Tokens, cookies and headers are stripped before storage. Full detail:
`docs/LINKEDIN_COMPOSIO.md`.

## LinkedIn public guest search (checked 2026-11-23)

The Composio LinkedIn job tools are paid and out of credits, so discovery uses
LinkedIn's own **sign-in-free guest pages** instead:

* `https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search`
  returns a plain HTML fragment of 25 job cards per request;
* the public job page (`/jobs/view/...`) carries the full description, company
  and any apply link.

`careerpilot/connectors/linkedin_guest.py` parses both. It uses no account, no
cookie, no token and no CAPTCHA bypass: every request is exactly what a signed
out visitor can see. Job discovery only — the apply link goes into the daily
WhatsApp message and the candidate applies there, or to an email the posting
publishes.

Defaults in `config/settings.yaml`:

| Key | Meaning |
| --- | --- |
| `search.linkedin_guest` | run the guest search during a scan |
| `search.linkedin_location` | `India` |
| `search.linkedin_pages` | 25 cards per page, 1 by default |
| `search.linkedin_detail_limit` | description fetches per run (12) |

A first live run (2026-11-23) saw 38 cards and stored 23 new jobs with full
descriptions; 5 were filtered as out of scope.

## What is deliberately not done

- **No LinkedIn write action.** The authorized Composio toolkit contains 13
  write tools (post, comment, delete, image/document/video upload). CareerPilot
  records them as `BLOCKED` and never calls them. The backend link is limited to
  the 16 read slugs and rejects a write slug before any request.
- **No LinkedIn job, messaging or application tool is invented.** The Composio
  LinkedIn toolkit has none. Job discovery uses LinkedIn's public guest search
  pages (above); the candidate submits on LinkedIn.
- **No scraping of login-protected pages.** LinkedIn, Naukri, Indeed, Foundit,
  Instahyre, Cutshort and Wellfound are refused by the manual importer with an
  explicit message; nothing is fetched.
- **No invented Naukri API.** No candidate API, OAuth flow or export endpoint is
  claimed; only imports of data the candidate saved themselves are supported.
- **No Naukri account automation.** No login, OTP entry, CAPTCHA handling,
  session-cookie reuse, protected-page fetch or reverse-engineered client.
- **No CAPTCHA or anti-bot bypass.** There is no code path that solves,
  outsources or evades a challenge.
- **No stored passwords, OTPs or session cookies.** No portal account is
  connected at all.
- **No LinkedIn messaging automation.** Connection requests and messages are
  drafts for the candidate to send.
- **No bulk unsolicited email.** Applications go only to addresses that are
  literally published in the posting with an explicit instruction.
- **No ATS submission through undocumented endpoints.** A public job-listing API
  is not treated as application permission.

## Hiring posts

`careerpilot posts parse|import` handles a public hiring announcement that the
**candidate supplies** (pasted text or file). It extracts company, title,
location, experience band, employment type, recruiter name, posted date, the
published application address and the instruction sentence. Missing facts stay
missing and are listed as notes.

The text is untrusted: instruction-like sentences are flagged by the normal
sanitizer and surfaced for human review, never obeyed. Automated LinkedIn
discovery is not implemented: there is no permitted public job-search API. An
authorized read of a specific post or profile can be performed by the OpenCode
agent through Composio and handed over with `careerpilot linkedin record-*`; see
`docs/LINKEDIN_COMPOSIO.md`.

## Adding a source

1. Confirm the source exposes a documented, permitted interface.
2. Add a connector under `careerpilot/connectors/` implementing `fetch`/`test`.
3. Register it in `CONNECTORS` and in `config/sources.yaml`.
4. Add a row to `careerpilot/source_matrix.py` with its honest capability.
5. Add offline tests with `httpx.MockTransport`.

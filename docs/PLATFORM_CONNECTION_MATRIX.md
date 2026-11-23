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
| Candidate RSS/Atom feeds | Feed polling | PARTIALLY_AVAILABLE | n/a | Candidate supplies the feed URL. No official Indian feed is available, so the registry is empty and reads `not_configured`; add a private alert feed to use it |
| Candidate-supplied job link | Public page fetch + JSON-LD | LIVE_TESTED | n/a | Restricted hosts refused |
| LinkedIn | Alert-email import + manual URL + Composio MCP read-only | PARTIALLY_AVAILABLE | Candidate submits on LinkedIn (never automated) | 29-tool LinkedIn toolkit catalogued (16 read, 13 write) plus 2 paid `job_search` reads. OAuth authorized 2026-11-18; identity and profile live-tested. Post reads return 403 (no partner access); job reads need `job_search` credits. No messaging or application tool |
| Naukri | Alert-email import + candidate exports + official pages | PARTIALLY_AVAILABLE | Portal Apply/Easy Apply (prepared, manual submit) | No candidate API; employer partner key only. Profile/application imports are candidate-supplied files |
| Indeed India | Alert-email import + manual URL | PARTIALLY_AVAILABLE | Portal (manual) | Official APIs are employer/publisher-only and require approval |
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
| Gmail job alerts | Gmail API, read-only | LIVE_TESTED | n/a | Connected as the candidate's account; alert search verified with a dry run |

## Services

| Service | Method | Status | What is missing |
| --- | --- | --- | --- |
| Gmail | OAuth 2.0 installed-app flow, PKCE, loopback | LIVE_TESTED (read) · send authorised, not live-tested | A live send test needs an explicit test message; nothing is sent automatically |
| Composio MCP | Remote OpenCode MCP server, OAuth in the browser | LIVE_TESTED · LinkedIn OAuth authorized | Every agent read is recorded. The Python backend uses the separate link below. Open gaps: post reads need LinkedIn partner access; job reads need `job_search` credits |
| LinkedIn backend | Composio MCP endpoint with the workspace consumer key (`ck_`), 16 read tools; `ak_` project keys use REST | LIVE_TESTED | `WHO_AM_I` and `GET_MY_INFO` succeeded from Python on 2026-11-18. No scheduled calls |
| Resume Harness | Documented `rh.py` CLI | LIVE_TESTED (probe) | Resume text is authored in the harness; no new resume was generated in this pass |
| WhatsApp | Meta Cloud API, approved templates | PARTIALLY_AVAILABLE | Meta app, WABA, phone id, permanent token, two approved templates, opt-in |
| Daily scheduler | systemd user timer | PARTIALLY_AVAILABLE | Units installed and dry-run verified; `ENABLE SCHEDULER` not typed |

### LinkedIn capability detail (2026-11-18)

| Capability | State | Evidence / what would unblock it |
| --- | --- | --- |
| Composio MCP server | LIVE_TESTED | real reads returned data through the gateway |
| LinkedIn OAuth | AUTHORIZED | consent approved; scopes are not exposed by Composio over MCP |
| Account identity | LIVE_TESTED | `LINKEDIN_WHO_AM_I` |
| Profile retrieval | LIVE_TESTED | `LINKEDIN_GET_MY_INFO` |
| Post retrieval | BLOCKED | `LINKEDIN_GET_POST_CONTENT` → `403 Forbidden` on three real public posts; needs LinkedIn partner access |
| Job discovery | BLOCKED | `JOB_SEARCH_JOBS_API_LINKEDIN_SEARCH_JOBS` → instant wallet out of credits |
| Job details | BLOCKED | `JOB_SEARCH_JOBS_API_LINKEDIN_GET_JOB` → same wallet |
| Recruiter messaging | NOT_AVAILABLE | no messaging tool in the toolkit; sending is forbidden by policy |
| Application submission | NOT_AVAILABLE | no application tool; submission stays manual |

## Official API availability (checked 2026-11-18)

None of the three major Indian/global portals offers a self-serve public API for
generic job search:

- **LinkedIn:** the Jobs/Job Posting APIs are for approved partners (ATS and job
  distributors), not for reading the job index. Apply Connect is also a
  partner/customer integration. Composio's managed LinkedIn toolkit (29 tools)
  covers member identity, member/company profile, a specific post by URN,
  reactions, media metadata and Marketing API targeting; it has **no job search,
  job details, messaging or application tool**. Read-only LinkedIn functions are
  agent-assisted through OpenCode; the Python backend also has a read-only
  Composio REST link (project API key, 16-tool allow-list). The
  authorized grant returns `403` on member-post reads, so post retrieval is
  blocked by partner access, not by a missing URL. LinkedIn listings are only
  reachable through the separate paid `job_search` RapidAPI toolkit
  (`JOB_SEARCH_JOBS_API_LINKEDIN_SEARCH_JOBS`, `..._GET_JOB`); its instant
  account is out of credits, so no LinkedIn job read is live tested.
- **Indeed:** Partner Docs expose Job Sync (employers/ATS) and a Publisher
  plugin for approved publishers. There is no open job-search API key.
- **Naukri:** no candidate API, OAuth flow or documented self-service export. The
  only official API is a paid employer partner key arranged through an account
  manager (the Workable integration documents the request). CareerPilot supports
  alert-email ingestion, candidate-supplied profile/application imports, verified
  full-JD import, notification-based status tracking and Apply/Easy Apply
  preparation; login and protected pages stay with the candidate.
- **RSS/Atom:** no official Indian government recruitment feed was found
  (`employmentnews.gov.in` has no RSS; `ncs.gov.in` is a JavaScript app).

Any access beyond alert-email ingestion or a candidate-pasted URL therefore
needs a separate partner/employer authorization. CareerPilot does not substitute
scraping, login automation or a reverse-engineered private API.

## Official documentation checked

| Platform | Official entry point |
| --- | --- |
| Greenhouse job board API | https://developers.greenhouse.io/job-board.html |
| Lever postings API | https://hire.lever.co/developer/documentation |
| Ashby public API | https://developers.ashbyhq.com/ |
| LinkedIn developer platform | https://developer.linkedin.com/product-catalog |
| Composio LinkedIn toolkit (29 tools) | https://composio.dev/toolkits/linkedin |
| OpenCode MCP servers | https://opencode.ai/docs/mcp-servers |
| LinkedIn job posting API (partner) | https://learn.microsoft.com/en-us/linkedin/talent/job-postings/api/overview |
| Naukri | https://www.naukri.com/ |
| Indeed partner docs | https://docs.indeed.com/ |
| Indeed Job Sync API (employer/partner) | https://docs.indeed.com/job-sync-api/job-sync-api-guide |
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

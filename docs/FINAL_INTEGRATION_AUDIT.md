# Final integration audit

Date of audit: **2026-11-18** (Asia/Kolkata). Everything below was verified on
this machine, not taken from a previous report.

## 1. State found at the start of this run

| Item | Reported before the run | Verified at the start |
| --- | --- | --- |
| Git commit | `7b801e4` | `7b801e4` (clean tree) |
| Package version | "2.0" | **1.3.0** in `careerpilot/__init__.py` and `pyproject.toml` |
| Database schema | v5 | v5 (`schema_migrations` = 1,2,3,4,5) |
| Tests | 402 passing | **402 passed** |
| Applications | 2 | 2 (1 `RESUME_REQUESTED`, 1 `SHORTLISTED`) |
| Jobs | not reported | 9 stored, 6 job sources |
| Gmail | implementation reported, account not connected | confirmed not connected (no client JSON, no token) |
| Resume Harness | profile projection + manual handoff | confirmed; `rh.py` reachable, person resolvable |
| WhatsApp | design only | confirmed code-complete, no credentials |
| Scheduler | disabled | confirmed off (`enabled=0`, never run) |
| LinkedIn/Naukri/Indeed | not connected | confirmed: no public candidate API used |

The package version claim of "2.0" was therefore **not** true at the start; the
spec label had run ahead of the code. This run implements the remaining v2.0
scope and bumps the version to **2.0.0**.

## 2. What this run implemented

| Area | Change | File |
| --- | --- | --- |
| Connection honesty | Single status aggregator with five independent facts per platform | `careerpilot/connections.py` |
| Dashboard | `/connections` page, sidebar entry, `/api/connections` JSON | `careerpilot/web/app.py`, `templates/connections.html`, `templates/base.html` |
| CLI | `careerpilot connections [--json] [--no-probe]` | `careerpilot/cli.py` |
| Alert parsing | Portal alert emails are parsed into jobs (title, company, location, employment type) | `careerpilot/gmail/alert_parse.py` |
| Alert ingestion | Structured listings imported with portal tags, dedupe and caps; unparseable links become manual actions | `careerpilot/gmail/alerts.py` |
| Resume Harness | Headless `prepare` (company/job/app/settings) and `generate` (truth → lint → build → check → export) | `integrations/resume_harness/generate.py` |
| Resume CLI | `careerpilot resume prepare <app>` and `careerpilot resume generate <app>` | `careerpilot/cli.py` |
| Gmail capability check | `careerpilot gmail verify` reports read and send separately, never sends | `careerpilot/gmail/verify.py`, `careerpilot/cli.py` |
| Tests | 402 → **480** offline tests | `tests/test_alert_parse.py`, `test_connections.py`, `test_resume_generate.py`, `test_gmail_verify.py`, extended `test_pipeline_e2e.py`, `test_gmail_alerts.py` |
| Config | Version 2.0.0, `.env.example` completed | `pyproject.toml`, `careerpilot/__init__.py`, `.env.example` |

## 3. Per-capability verdict

| Capability | Implemented | Verified locally | Needs the candidate |
| --- | --- | --- | --- |
| India-wide discovery (28 locations, 65 roles) | yes | yes | — |
| ATS discovery (Greenhouse/Lever/Ashby) | yes | live scan, 0 failures | — |
| Company career pages | yes | live scan, 0 failures | more company URLs to widen coverage |
| RSS/Atom alert feeds | yes | yes | feed URLs |
| Manual job import | yes | yes | job URLs |
| LinkedIn hiring-post import | yes | yes | post URLs or alert email |
| LinkedIn identity/profile read (Composio MCP) | yes | live: `WHO_AM_I`, `GET_MY_INFO` | — |
| LinkedIn post read (Composio MCP) | yes | `403` on 3 real public posts | LinkedIn partner access (not available to individuals) |
| LinkedIn job discovery (paid `job_search` toolkit) | catalogued, not funded | attempted, wallet out of credits | Composio credits or own RapidAPI account |
| Naukri discovery | no API used | — | Naukri alert email |
| Indeed discovery | no API used | — | Indeed alert email |
| Gmail read (alerts, replies) | yes | offline tests only | OAuth client JSON + consent |
| Gmail send | yes | offline tests only | consent + `CAREERPILOT_GMAIL_SEND_ENABLED` |
| Published application email extraction | yes | yes | — |
| Approval-gated application email | yes | offline tests only | Gmail send access |
| Rule-based auto email | code-complete, disabled | offline tests | `ENABLE RULE-BASED APPLICATION EMAIL` |
| Resume Harness profile read | yes | live probe | — |
| Resume Harness headless setup | yes | offline tests (fake runner) | run once against the real harness |
| Resume build/validation/export | yes | offline tests (fake runner) | resume text authored in the harness |
| Resume authoring from a JD | not exposed by the harness | — | harness agent workflow |
| ATS direct submission | not available | — | candidate submits |
| Application tracker | yes | yes | — |
| Recruiter reply sync | yes | offline tests only | Gmail read access |
| WhatsApp notifications | code-complete, disabled | offline tests | Meta approval |
| Dashboard + JSON API | yes | yes | — |
| Scheduler | yes, off | real dry run, 0 failures | `ENABLE SCHEDULER` |

## 4. Honest limitations

1. **No portal has a public candidate job API.** LinkedIn, Naukri, Indeed,
   Foundit, Instahyre, Cutshort, Hirist, iimjobs, TimesJobs, Freshersworld,
   Apna and Wellfound are supported through alert email and manual import only.
   Nothing in this project scrapes, logs in, or bypasses a CAPTCHA.
2. **No ATS exposes a candidate application-submission API.** Greenhouse,
   Lever and Ashby publish *listing* APIs. Submission stays a candidate action.
3. **Resume text is not generated by CareerPilot.** The harness authors the
   resume through its own agent workflow (`app save resume-md`). CareerPilot can
   create the company/job/application records, save the start-menu settings, run
   truth/lint/build/check/export, and verify the exported file exists.
4. **Gmail and WhatsApp are not connected.** Both need the candidate's own
   account authorization. No credential exists in this environment.
5. **The scheduler has never run a real (non-dry) cycle.** It is off until the
   candidate types `ENABLE SCHEDULER`.

## 5. Data safety

- Backup before any change:
  `~/careerpilot-data/backups/careerpilot-backup-20261117-235837-pre-v2-core.zip`
  (verified).
- `PRAGMA integrity_check` = `ok`; schema v5; both applications preserved with
  their original statuses.
- No harness file, harness database or contact file was read or written.
- No secret, token, password or OTP was printed or stored in the repository.

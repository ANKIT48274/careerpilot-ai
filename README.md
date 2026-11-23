# CareerPilot AI

Local, single-user career platform for autonomous job discovery, explainable
matching, application tracking, and a controlled handoff to the Resume Harness.

CareerPilot AI is a separate project. It never modifies the Resume Harness and
never reads the harness's private contact files. The only link between the two
is a documented, read-only CLI projection plus a manual job-packet handoff.

## What it does

- Discovers public job postings from Greenhouse, Lever, Ashby, Workable keyword
  search, official careers
  pages (HTML / JSON-LD), candidate-supplied RSS/Atom alert feeds, and manual
  URL import.
- Filters postings against the candidate's real preferences: 62 role titles
  across seven families (VAPT/offensive, web & API, network, AI security,
  general cybersecurity, SOC, IT infrastructure), India-wide locations (all
  regions plus `Anywhere in India` and `Remote (India)`), early-career
  experience with a 1–3 year secondary band, and onsite / hybrid / remote modes.
  Internships, contracts, apprenticeships and graduate-trainee roles are all in
  scope, and there is no salary filter.
- Extracts requirements deterministically from a curated skill catalogue. It
  does not guess skills that are not in the catalogue.
- Scores each job with a transparent, weighted breakdown. The score is a
  CareerPilot relevance score, **not** an ATS score.
- Tracks applications as a CRM with a forward-only lifecycle and explicit
  submission confirmation.
- Produces draft-only outreach, interview preparation, skill-gap analysis,
  daily/monthly reports, notifications, backups, and exports.
- Prepares each application inside CareerPilot — checklist, missing documents and
  likely questions with evidence-grounded outlines — then waits for the
  candidate's explicit `REVIEWED` acknowledgement. Submission stays manual.
- Lets the candidate edit search preferences and manage RSS/Atom alert feeds from
  the dashboard instead of editing YAML.
- Hands a complete job packet to the Resume Harness for manual resume
  generation, then records the returned resume reference.
- Extracts **published application emails**: an address becomes an apply route
  only when the posting explicitly says to send an application, resume or CV to
  it. Support, sales, billing and `no-reply` addresses are never used.
- Runs the email-application workflow in three modes — draft only, approval
  required (default), and explicitly activated rule-based sending — with
  duplicate, recipient-history and daily-limit protection.
- Reads job-alert emails and recruiter replies through Gmail read-only access,
  and records a message id as submission evidence.
- Parses candidate-supplied hiring posts, and reports a source capability matrix
  so it is always clear what is automated, read-only, manual or not attempted.
- Sends optional one-way WhatsApp status notifications through the official Meta
  Cloud API, disabled until credentials, templates and consent exist.

## Safety guarantees

- Local-only by default: the dashboard binds to `127.0.0.1`, data lives outside
  the source tree, files are created with private permissions.
- No application is submitted through a private ATS API, and no portal account
  is connected. Public Greenhouse, Lever, Ashby and Workable forms can be filled and
  submitted in a real browser; an unknown required question or a CAPTCHA stops
  that job instead of guessing. Outreach defaults to `draft_only`; email
  applications default to `approval_required`, which needs an approved draft, an
  approved application and an explicit `SEND` confirmation. Both a provider and
  `CAREERPILOT_GMAIL_SEND_ENABLED=true` (or SMTP credentials) are required.
- Applications go only to addresses published in the posting. Nothing is
  guessed, and no bulk or unsolicited mail is possible: `job_id` is unique,
  duplicate sends are refused and repeated recipients inside the lookback window
  are blocked.
- No LinkedIn/Naukri/Indeed scraping, no login automation, no CAPTCHA bypass,
  no mass outreach.
- Job descriptions are treated as untrusted data. Instruction-like text is
  flagged and never followed.
- No invented facts: missing salary, dates, experience, or contact details stay
  missing or are reported as gaps.

## See it run

![Offline demo — 30 seconds](docs/demo/careerpilot-demo.gif)

A real terminal session in a throwaway data directory: init, environment check,
sample import, job list, policy gates, schedule, daily digest. No account, no
network, no real data.

- [MP4 version](https://github.com/ANKIT48274/careerpilot-ai/releases/download/demo-2026-11-23/careerpilot-demo.mp4) (1 MB, plays in the browser)
- [1080p version for social posts](docs/demo/linkedin-demo.mp4) (31s, 1.4 MB)
- Regenerate them with `./scripts/record-demo.sh`; a posting kit with honest
  claims and caption drafts is in [docs/demo/linkedin-post.md](docs/demo/linkedin-post.md).

## Requirements

- Linux (developed and tested on Linux)
- Python 3.10+ (`python3`, no virtualenv required)
- Optional: `notify-send` for desktop notifications
- Optional: Resume Harness checked out at `~/resume-harness`

## Quick start

```bash
git clone https://github.com/ANKIT48274/careerpilot-ai.git
cd careerpilot-ai

# One command: .venv, dependencies, .env with generated secrets, database,
# environment check. Add --browser to install Playwright + Chromium for ATS
# form filling.
./install.sh

# From here the `careerpilot` command is on the venv path.
. .venv/bin/activate
careerpilot doctor
careerpilot status

# Discover and analyse jobs.
careerpilot sources test
careerpilot jobs scan --limit 100
careerpilot jobs analyze

# Inspect the best matches.
careerpilot jobs list --order match --min-score 55

# Start the local dashboard (reads the password from .env).
./scripts/run-dashboard
# or: python3 scripts/careerpilot dashboard
```

Read the generated dashboard password with:

```bash
sed -n 's/^CAREERPILOT_DASHBOARD_PASSWORD=//p' .env
```

## Common commands

```bash
careerpilot status                       # platform summary
careerpilot jobs scan --dry-run          # fetch without storing
careerpilot jobs show <job-id>           # requirements, score, gaps
careerpilot jobs list --employment-type internship --posted-within-days 14 --skill python
careerpilot jobs shortlist <job-id>
careerpilot applications create <job-id>
careerpilot applications prepare <app-id>          # checklist, questions, documents
careerpilot applications reviewed <app-id> --confirm REVIEWED
careerpilot resume handoff <app-id>      # write a job packet for the harness
careerpilot resume attach <ho-id> --ref /path/to/resume.pdf
careerpilot outreach draft <app-id> hr_intro --email recruiter@company.com
careerpilot applications kanban
careerpilot preferences show             # locations, roles, modes, freshness
careerpilot preferences coverage --apply # India-wide roles + locations
careerpilot sources matrix               # what is automated vs manual per source
careerpilot posts parse --file post.txt  # read a candidate-supplied hiring post
careerpilot email-routes scan --all      # extract published application emails
careerpilot apply check <job-id>         # eligibility, with every reason printed
careerpilot apply prepare <job-id>       # application + signed email draft
careerpilot apply approve <app-id> --confirm APPROVE
careerpilot apply send <app-id> --confirm SEND
careerpilot gmail alerts --dry-run       # job-alert inbox, read-only
careerpilot notify whatsapp status
careerpilot sources feed list            # registered alert feeds
careerpilot reports daily
careerpilot backup create
```

Use `--json` before the subcommand for machine-readable output:
`careerpilot --json status`.

## Project layout

```
careerpilot-ai/
├── careerpilot/            # application package (CLI, DB, connectors, web)
│   ├── connectors/         # Greenhouse, Lever, Ashby, Workable, careers, feeds, manual
│   └── web/                # FastAPI dashboard, templates, static assets
├── integrations/
│   └── resume_harness/     # read-only connector + manual handoff
├── config/                 # non-secret YAML configuration
├── docs/                   # documentation (this folder)
├── scripts/                # bootstrap, CLI shim, dashboard starter
├── tests/                  # pytest suite (offline)
└── pyproject.toml
```

Private data is stored at `~/careerpilot-data` by default: SQLite database,
job packets, drafts, reports, backups, logs, and the manual profile fallback.

## Documentation

- [PROJECT_REPORT.md](docs/PROJECT_REPORT.md) — current status, pipeline, safety gates, verification
- [INSTALLATION.md](docs/INSTALLATION.md)
- [CONFIGURATION.md](docs/CONFIGURATION.md)
- [ARCHITECTURE.md](docs/ARCHITECTURE.md)
- [API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md)
- [DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md)
- [CONNECTORS.md](docs/CONNECTORS.md)
- [SOURCES.md](docs/SOURCES.md)
- [PLATFORM_CONNECTION_MATRIX.md](docs/PLATFORM_CONNECTION_MATRIX.md)
- [APPLICATIONS.md](docs/APPLICATIONS.md)
- [FINAL_INTEGRATION_AUDIT.md](docs/FINAL_INTEGRATION_AUDIT.md)
- [REQUIRED_USER_ACTIONS.md](docs/REQUIRED_USER_ACTIONS.md)
- [FINAL_TEST_REPORT.md](docs/FINAL_TEST_REPORT.md)
- [RESUME_HARNESS_INTEGRATION.md](docs/RESUME_HARNESS_INTEGRATION.md)
- [GMAIL_SETUP_AND_VERIFICATION.md](docs/GMAIL_SETUP_AND_VERIFICATION.md)
- [LINKEDIN_INTEGRATION.md](docs/LINKEDIN_INTEGRATION.md)
- [NAUKRI_INTEGRATION.md](docs/NAUKRI_INTEGRATION.md)
- [INDEED_INTEGRATION.md](docs/INDEED_INTEGRATION.md)
- [WHATSAPP_INTEGRATION.md](docs/WHATSAPP_INTEGRATION.md)
- [SECURITY.md](docs/SECURITY.md)
- [TESTING.md](docs/TESTING.md)
- [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)
- [GMAIL_OAUTH_PLAN.md](docs/GMAIL_OAUTH_PLAN.md)
- [WHATSAPP_NOTIFICATIONS.md](docs/WHATSAPP_NOTIFICATIONS.md)
- [CHANGELOG.md](docs/CHANGELOG.md)
- [AGENTS.md](docs/AGENTS.md)

## Status

Version 2.0.0, database schema v5. Discovery, matching, tracking, outreach
drafts, reporting, backup, the dashboard, application preparation,
published-email extraction, email applications, job-alert parsing, the
connection matrix and the Resume Harness headless handoff are implemented and
covered by **700+ offline tests**.

Gmail OAuth, approval-gated sending, reply detection and job-alert ingestion are
implemented; the live connection still needs your Desktop-app OAuth client and
consent. WhatsApp notifications are implemented but disabled until a Meta app
and approved templates exist. The scheduler and rule-based sending are disabled
until you explicitly enable them. Public ATS forms (Greenhouse, Lever, Ashby,
Workable, SmartRecruiters)
can be filled and submitted; Naukri, LinkedIn Easy Apply and Indeed need a
signed-in account and stay manual by design.

Run `careerpilot connections` for the honest per-platform state and see
[REQUIRED_USER_ACTIONS.md](docs/REQUIRED_USER_ACTIONS.md) for the one-time
external setup list.

## Licence and use

Personal project. Use it for your own job search and respect every site's terms
of service. CareerPilot avoids platforms whose terms prohibit automated access.

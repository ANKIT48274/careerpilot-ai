# API documentation

Two interfaces are available: a command-line interface and a local web
dashboard with a small JSON API. Use the global `--json` flag before the
subcommand for machine-readable CLI output:

```bash
python3 scripts/careerpilot --json status
```

## CLI

### Global

| Command | Purpose |
| --- | --- |
| `careerpilot init` | Create data directory, schema, seeds |
| `careerpilot doctor [--json]` | Environment, config, integration checks |
| `careerpilot config-check` | Validate YAML and required settings |
| `careerpilot status [--json]` | Counts, profile, scheduler summary |

### Sources

| Command | Purpose |
| --- | --- |
| `careerpilot sources list` | Show configured sources and health |
| `careerpilot sources test [--kind KIND]` | Live connector test (bounded) |
| `careerpilot sources feed add --name NAME --url URL` | Register an alert feed |
| `careerpilot sources feed list [--json]` | Registered feeds with health |
| `careerpilot sources feed test FEED_ID [--limit N]` | Fetch sample entries |
| `careerpilot sources feed scan FEED_ID [--limit N] [--dry-run]` | Scan one feed |
| `careerpilot sources feed enable\|disable\|remove FEED_ID` | Manage a feed |
| `careerpilot sources matrix [--json]` | Capability matrix for every source |

### Jobs

| Command | Purpose |
| --- | --- |
| `careerpilot jobs scan [--limit N] [--dry-run]` | Discover postings |
| `careerpilot jobs analyze [--limit N] [--force] [--refresh-profile]` | Score stored jobs |
| `careerpilot jobs list [--status] [--company] [--location] [--source] [--text] [--limit] [--order] [--min-score] [--mode] [--employment-type] [--posted-since YYYY-MM-DD] [--posted-within-days N] [--skill SKILL ...] [--skill-mode any\|all] [--role]` | List jobs with advanced filters |
| `careerpilot jobs search QUERY [--limit N]` | Search titles/descriptions |
| `careerpilot jobs show JOB_ID` | Full record, requirements, matches |
| `careerpilot jobs shortlist JOB_ID [--notes TEXT]` | Flag and create an application |
| `careerpilot jobs import (--url URL \| --file FILE)` | Manual import |

### Companies and recruiters

| Command | Purpose |
| --- | --- |
| `careerpilot companies list` | Registry |
| `careerpilot companies research [COMPANY] [--all] [--limit N]` | Bounded public research |
| `careerpilot companies show COMPANY` | Research facts |
| `careerpilot recruiters list [--job ID] [--company NAME] [--all]` | Public contacts |
| `careerpilot recruiters research --job ID` | Discover public contacts |

### Applications

| Command | Purpose |
| --- | --- |
| `careerpilot applications list [--status] [--text] [--limit]` | Tracker list |
| `careerpilot applications show APP_ID` | Record, events, drafts |
| `careerpilot applications create JOB_ID [--notes]` | Create (duplicate-safe) |
| `careerpilot applications status APP_ID STATUS [--note] [--confirmation]` | Transition |
| `careerpilot applications note APP_ID NOTE` | Add a note |
| `careerpilot applications followup APP_ID YYYY-MM-DD [--note]` | Schedule follow-up |
| `careerpilot applications kanban` | Column counts |
| `careerpilot applications stats [--days N]` | Counts, rejection gaps, follow-ups |
| `careerpilot applications prepare APP_ID` | Build checklist, questions, document gaps |
| `careerpilot applications prep APP_ID` | Print existing preparation |
| `careerpilot applications reviewed APP_ID --confirm REVIEWED` | Record human review |

Allowed statuses: `DISCOVERED`, `ANALYZED`, `SHORTLISTED`, `RESUME_REQUESTED`,
`RESUME_READY`, `APPLICATION_READY`, `USER_APPROVED`, `APPLIED`, `FOLLOW_UP`,
`INTERVIEW`, `TECHNICAL_ROUND`, `HR_ROUND`, `OFFER`, `REJECTED`, `WITHDRAWN`,
`CLOSED`. `APPLIED` requires `--confirmation`. Invalid transitions return an
error; terminal statuses are always allowed.

### Resume handoff

| Command | Purpose |
| --- | --- |
| `careerpilot resume status` | Harness availability (read-only) |
| `careerpilot resume handoff APP_ID` | Write `job_packet.json` + `.md` |
| `careerpilot resume packet APP_ID` | Print the packet |
| `careerpilot resume attach HANDOFF_ID --ref PATH` | Attach a returned resume |

`attach` verifies an absolute path. A missing path leaves the handoff as
`reference_unverified`; an existing path marks it `resume_ready`.

### Outreach

| Command | Purpose |
| --- | --- |
| `careerpilot outreach draft APP_ID KIND [--email] [--name]` | Create a draft |
| `careerpilot outreach list [--application-id] [--status]` | List drafts |
| `careerpilot outreach show DRAFT_ID` | Read a draft |
| `careerpilot outreach edit DRAFT_ID [--subject] [--body] [--email] [--name]` | Edit before approval |
| `careerpilot outreach approve DRAFT_ID --confirm APPROVE [--approver]` | Approve |
| `careerpilot outreach export DRAFT_ID` | Write a private `.eml` file |
| `careerpilot outreach sent DRAFT_ID --confirm SENT [--note]` | Record a manual send |
| `careerpilot outreach reply DRAFT_ID SUMMARY` | Record a reply |

Kinds: `application_email`, `hr_intro`, `referral_request`, `follow_up`,
`interview_confirmation`, `availability`, `thank_you`, `linkedin_note`.

Sending is approval-based and provider-selectable:

| Command | Purpose |
| --- | --- |
| `careerpilot outreach providers [--json]` | Show the selected provider and SMTP availability |
| `careerpilot outreach send DRAFT_ID --confirm SEND [--provider none\|smtp\|gmail_api]` | Send one approved draft |

`--provider` defaults to `CAREERPILOT_EMAIL_PROVIDER`, else `smtp` when SMTP is
fully configured, else `none` (which refuses and leaves the draft exportable).

### Gmail (OAuth 2.0)

| Command | Purpose |
| --- | --- |
| `careerpilot gmail status [--json]` | Configured/connected state, account, scopes, send flag |
| `careerpilot gmail connect [--no-browser] [--timeout N]` | Loopback + PKCE consent, then store the token (0600) |
| `careerpilot gmail sync [--limit N]` | Check threads CareerPilot sent into for replies |
| `careerpilot gmail revoke` | Revoke at Google and delete the local token |
| `careerpilot gmail alerts [--limit N] [--query Q] [--dry-run]` | Ingest job-alert emails read-only |

No secret, token or authorization code is printed. `gmail connect` requires
`CAREERPILOT_GMAIL_CLIENT_FILE` (Desktop-app client JSON) and refuses a Web
client. Sending additionally requires `CAREERPILOT_GMAIL_SEND_ENABLED=true`, an
approved draft with a recipient, and no unresolved `{{PLACEHOLDER}}` tokens.

### Preferences

| Command | Purpose |
| --- | --- |
| `careerpilot preferences show [--json]` | Print locations, roles, modes, experience, freshness |
| `careerpilot preferences edit --file prefs.json` | Merge and validate a JSON preference patch |
| `careerpilot preferences coverage [--apply] [--json]` | Role-family coverage; `--apply` merges the India-wide defaults |

### Published application routes

| Command | Purpose |
| --- | --- |
| `careerpilot email-routes scan JOB_ID \| --all [--json]` | Extract and record published addresses |
| `careerpilot email-routes show JOB_ID [--json]` | Addresses recorded with confidence and verification |

Only addresses that literally appear in the posting are recorded. An address is
an application route only when the surrounding text contains an explicit
apply/send-resume instruction; otherwise it is stored as a mention without an
instruction and cannot be used for sending.

### Email application workflow

| Command | Purpose |
| --- | --- |
| `careerpilot apply policy show [--json]` | Current mode, families, score floor, limit, signature |
| `careerpilot apply policy set [--mode] [--family] [--min-score] [--daily-limit] [--signature-name] [--allow-unpublished] [--enable\|--disable] [--confirm PHRASE]` | Change the policy |
| `careerpilot apply check JOB_ID [--json]` | Eligibility with every check and reason (exit 3 when blocked) |
| `careerpilot apply prepare JOB_ID [--json]` | Create the application and its email draft |
| `careerpilot apply approve APP_ID --confirm APPROVE` | Approve one application |
| `careerpilot apply send APP_ID --confirm SEND [--provider]` | Send one approved application |
| `careerpilot apply run --confirm SEND [--json]` | Rule-based queue run (mode 3 only) |

### Hiring posts

| Command | Purpose |
| --- | --- |
| `careerpilot posts parse (--text TEXT \| --file FILE) [--url URL]` | Read the facts a candidate-supplied post states |
| `careerpilot posts import (--text TEXT \| --file FILE) [--url URL]` | Store it as a job and record its apply route |

### Notifications

| Command | Purpose |
| --- | --- |
| `careerpilot notify whatsapp status [--json]` | Enabled/configured state, templates, transport |
| `careerpilot notify whatsapp send --kind digest\|alert [--param VALUE] --confirm SEND` | Send one approved template |

### Interviews, skills, reports, profile

| Command | Purpose |
| --- | --- |
| `careerpilot interviews prep APP_ID` | Generate preparation |
| `careerpilot interviews evaluate INTERVIEW_ID --question Q --answer A` | Evaluate an answer |
| `careerpilot skills [--days N]` | Skill demand/gap analysis |
| `careerpilot reports daily [--date] [--no-notify]` | Daily digest |
| `careerpilot reports monthly` | Monthly skill report |
| `careerpilot reports overview` | Counters |
| `careerpilot profile status [--refresh]` | Projection source/revision |
| `careerpilot profile init-manual [--force]` | Manual projection template |

### Backup and automation

| Command | Purpose |
| --- | --- |
| `careerpilot backup create [--label]` | Verified ZIP backup |
| `careerpilot backup restore PATH --confirm "RESTORE"` | Restore |
| `careerpilot backup export` | JSON export |
| `careerpilot backup delete --confirm "DELETE ALL CAREERPILOT DATA"` | Delete with safety backup |
| `careerpilot scheduler status` | Timer state, next run |
| `careerpilot scheduler run [--dry-run] [--limit]` | Run the daily job |
| `careerpilot scheduler install` | Write systemd user units |
| `careerpilot scheduler enable --confirm "ENABLE SCHEDULER"` | Activate timer |
| `careerpilot scheduler disable --confirm "DISABLE SCHEDULER"` | Deactivate timer |
| `careerpilot dashboard [--reload]` | Run the local dashboard |

## Web dashboard

Authentication is required on every page except `/login` and `/health`.
Sessions are signed, `HttpOnly`, `SameSite=Strict` cookies. Every POST requires
the `_csrf` form field. Bind to `127.0.0.1` only.

### Pages

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/login` | Login form |
| POST | `/login` | Sign in (rate-limited) |
| POST | `/logout` | Sign out (CSRF) |
| GET | `/` | Overview |
| GET | `/jobs` | Job list with filters (employment type, posted window, skills, mode) |
| GET | `/feeds` | Alert feed management |
| GET | `/settings` | Search preference editor |
| GET | `/matches` | Best matches |
| GET | `/saved` | Saved jobs |
| GET | `/jobs/{job_id}` | Job detail |
| GET | `/companies`, `/companies/{id}` | Company registry/research |
| GET | `/recruiters` | Public contacts |
| GET | `/applications`, `/applications/{id}` | Tracker |
| GET | `/handoffs` | Resume handoffs |
| GET | `/outreach`, `/outreach/{id}` | Drafts |
| GET | `/interviews` | Interview preparation |
| GET | `/skills` | Skill gaps |
| GET | `/reports`, `/reports/{date}` | Reports |
| GET | `/automation` | Scheduler controls and Gmail connection status |
| GET | `/data` | Backup/export |

### Actions (POST, CSRF required)

| Path | Action |
| --- | --- |
| `/jobs/scan` | Run discovery |
| `/jobs/{id}/analyze` | Re-score |
| `/jobs/{id}/save`, `/ignore`, `/shortlist` | Job flags |
| `/jobs/{id}/research-company`, `/research-recruiter` | Bounded research |
| `/companies/{id}/research` | Company research |
| `/recruiters/research` | Recruiter research |
| `/applications/{id}/status`, `/note`, `/followup` | Tracker updates |
| `/applications/{id}/prepare`, `/applications/{id}/reviewed` | Preparation and review acknowledgement |
| `/feeds/add`, `/feeds/{id}/test\|scan\|enable\|disable\|remove` | Alert feed actions |
| `/settings` | Save validated search preferences |
| `/handoffs/{app_id}/create`, `/handoffs/{id}/attach` | Resume handoff |
| `/outreach/draft`, `/outreach/{id}/edit`, `/approve`, `/export`, `/sent`, `/reply` | Draft workflow |
| `/gmail/sync` | Check tracked Gmail threads for replies (409 when not connected) |
| `/interviews/{app_id}/prep`, `/interviews/{id}/evaluate` | Interview workflow |
| `/skills/snapshot` | Save a gap snapshot |
| `/reports/generate`, `/reports/monthly` | Generate reports |
| `/automation/run`, `/install`, `/enable`, `/disable` | Scheduler |
| `/data/backup`, `/data/export` | Backup/export |

### JSON API

All require a session cookie.

| Method | Path | Returns |
| --- | --- | --- |
| GET | `/api/overview` | Counters |
| GET | `/api/jobs?q=&status=&limit=` | Jobs (limit capped at 200) |
| GET | `/api/applications?status=` | Applications |
| GET | `/api/matches` | Up to 50 best matches |
| GET | `/api/connections` | Per-platform connection matrix (implemented/configured/connected/authorized/live-tested) |
| GET | `/health` | `{"ok": true, ...}` (public) |

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success |
| `1` | Error |
| `3` | Blocked (missing harness, unverified reference, dashboard not configured) |

# Changelog

All notable changes to CareerPilot AI.

## 2.0.1 — 2026-11-18

Alert ingestion fixes found by connecting a real mailbox. No new permissions,
no new scopes, no change to the send path.

### Fixed

- **Duplicate postings were collapsed.** ``parse_listings`` keyed listings on
  ``portal + path``; Indeed's digest uses ``in.indeed.com/rc/clk`` for every
  posting, so a 10-job alert produced a single listing. The full URL is now the
  identity, and a confident listing is additionally deduplicated on
  ``title + company`` because the same posting appears with different tracking
  links.
- **Opaque single-posting links were ignored.** ``cts.indeed.com/v3/<blob>``
  matches no path hint and no query key, so single-job match emails produced
  nothing. A long opaque path segment is now treated as a posting link.
- **``Company - City, State`` was swallowed as a location.** The pair is split
  into company and location, including LinkedIn's ``Company · Location`` form.
- **Feedback links became jobs.** ``No:``/``Maybe:``/``Yes:``/``Unsubscribe:``/
  ``Edit alert:``/``Manage email settings:`` lines are skipped.
- **A company containing a country name was read as a place.**
  ``Cravita Technologies India`` is a company; a line with a company suffix is
  no longer a location candidate.
- **Label and badge lines became companies.** ``Easily apply``,
  ``Actively recruiting``, ``4d``, ``Introduction``, ``Remote jobs``,
  ``jobs in 452001``, ``X and more`` and similar are rejected.
- **Partial listings were imported.** A listing is now stored only when title,
  company *and* location were all identified; anything less stays a manual
  action instead of inventing a field.
- **Every Indeed alert imported as one job.** ``canonicalize_url`` dropped the
  ``jk`` posting id, so all ``in.indeed.com/rc/clk/dl?jk=…`` links shared one
  dedupe key and the first job absorbed the rest. ``jk``/``vjk`` are now part of
  the canonical URL; a 23-listing run produced 19 distinct jobs.
- **Two alert jobs at one company merged.** An alert import has no description,
  so two empty fingerprints compared equal. Description fingerprinting now
  requires text on both sides.

### Changed

- **Alert search is narrower.** ``DEFAULT_QUERY`` excludes LinkedIn newsletter
  and messaging-digest senders (which carry no postings) and matches LinkedIn
  through its alert address; Indeed is matched on its alert senders.
- **Import batch size is explicit.** ``gmail alerts --max-imports N`` overrides
  the default five-per-run cap for a one-off backfill.
- Tests no longer inherit ``CAREERPILOT_GMAIL_*`` from the developer's ``.env``.

### Tests

- 459 → **480**: real Indeed digest, Indeed single-match, LinkedIn digest,
  conservative-import and Indeed-URL-identity regressions, plus alert-query
  assertions.

## 2.0.0 — 2026-11-18

Final v2.0 consolidation. Adds the connection-honesty layer, structured
job-alert parsing, headless Resume Harness setup/generation and a Gmail
capability self-check. No backend account was connected in this environment and
none is reported as connected.

### Added

- **Connection matrix** (`careerpilot/connections.py`, `careerpilot connections`,
  dashboard `/connections`, JSON `/api/connections`): five independent facts per
  platform (implemented / configured / connected / authorized / live tested) and
  a fixed status vocabulary. A platform cannot be shown as `CONNECTED` without a
  real signal; `tests/test_connections.py` enforces this.
- **Portal alert parsing** (`careerpilot/gmail/alert_parse.py`): job-alert
  emails from Naukri, LinkedIn, Indeed, Foundit, Hirist, TimesJobs, Freshersworld
  and similar are parsed into title, company, location and employment type.
  Requires both a title and a company; otherwise the link stays a manual action.
  The portal page is never fetched. Low-confidence links never become jobs.
- **Alert ingestion upgrade** (`careerpilot/gmail/alerts.py`): structured
  listings are stored with a portal `source_platform`, deduped, capped and marked
  as partial listings; dry-run and cap deferrals are reported separately from
  manual actions.
- **Resume Harness headless integration**
  (`integrations/resume_harness/generate.py`, `careerpilot resume prepare|generate`):
  creates the company/job/application through the documented CLI, saves the
  start menu, then runs `truth → lint → build → check → export`. A resume is only
  marked `RESUME_READY` when truth, lint and the ATS check pass and the exported
  file exists on disk. Ambiguous harness matches stop and ask the candidate.
- **Gmail capability check** (`careerpilot/gmail/verify.py`,
  `careerpilot gmail verify`): reports read and send capability separately,
  validates the Desktop-app client file, and never sends.
- **Tests**: 402 → 459 (`test_alert_parse`, `test_connections`,
  `test_resume_generate`, `test_gmail_verify`, extended pipeline and alert tests).
- **Documentation**: FINAL_INTEGRATION_AUDIT, PLATFORM_CONNECTION_MATRIX,
  GMAIL_SETUP_AND_VERIFICATION, LINKEDIN_INTEGRATION, NAUKRI_INTEGRATION,
  INDEED_INTEGRATION, WHATSAPP_INTEGRATION, REQUIRED_USER_ACTIONS,
  FINAL_TEST_REPORT; `.env.example` completed.

### Changed

- Version 2.0.0 (package and pyproject); schema remains v5.
- `gmail alerts` human output reports parsed portal jobs separately from ATS
  imports.

### Fixed

- Alert messages without a MIME type on the payload are still decoded.
- HTML alert bodies keep anchor `href` values, so portal links are not lost.
- A company line that merely contains a role word ("Acme Security") is no longer
  mistaken for the job title.

## 1.3.0 — 2026-11-17

Extends CareerPilot to the v2.0 specification: India-wide coverage, published
application-email extraction, approval-gated Gmail applications, hiring posts,
source capability reporting and optional WhatsApp notifications. No Resume
Harness code, schema or data was touched.

### Added

- **India-wide role taxonomy** (`config/roles.yaml`, `careerpilot/roles.py`):
  7 families, 62 titles with word-boundary matching and longest-title wins, plus
  evidence gates for SOC and IT-infrastructure families. A missing evidence item
  is reported as a gap and blocks the application.
- **India-wide search defaults** (`config/settings.yaml`): 28 locations covering
  every region plus `Anywhere in India` and `Remote (India)`; 62 target roles.
  `careerpilot preferences coverage [--apply]` reports and merges them without
  deleting the candidate's own entries.
- **Published application-email engine** (`careerpilot/email_routes.py`,
  `email-routes scan|show`): extracts only addresses that literally appear in the
  posting, classifies mailbox purpose, requires an explicit apply/resume/CV
  instruction, checks the company domain and records source, context, confidence
  and verification. Guessed addresses are impossible; support, sales, billing,
  privacy and no-reply addresses are excluded.
- **Email application workflow** (`careerpilot/apply.py`,
  `apply policy|check|prepare|approve|send|run`): modes `draft_only`,
  `approval_required` (default) and `rule_based`, an explicit seven-check
  eligibility gate, signed drafts that fill only the public name, duplicate and
  recipient-history protection, daily limits and an audit trail. Sending records
  the Gmail message id, timestamp and confirmation evidence.
- **Hiring-post handling** (`careerpilot/hiring_posts.py`, `posts parse|import`):
  reads company, title, location, experience, employment type, recruiter name,
  posted date, published application address and the instruction sentence from
  candidate-supplied text. Missing facts stay missing; untrusted content is
  flagged, never obeyed.
- **Job-alert ingestion** (`careerpilot/gmail/alerts.py`, `gmail alerts`):
  read-only Gmail search over a narrow alert query, metadata plus ≤500-character
  snippets, public ATS links imported, restricted portals recorded as manual
  actions, import caps and dry-run support.
- **Source capability matrix** (`careerpilot/source_matrix.py`,
  `sources matrix`) and `docs/SOURCES.md`: discovery, integration, alert, API,
  apply and messaging status per source, with terms and authentication notes.
- **WhatsApp notifications** (`careerpilot/whatsapp.py`,
  `notify whatsapp status|send`): template-only messages through the official
  Meta Cloud API, disabled by default, no WhatsApp Web automation.

### Changed

- Discovery records published application addresses at import time (manual
  import and alert ingestion), so the workflow can evaluate them immediately.
- `application` gains route, address, Gmail message id and confirmation evidence;
  `gmail_message` gains a `category` (`job_alert`, `application_sent`, `reply`).

### Database

- Schema **v5**, additive only: four `application` columns, `gmail_message.category`
  and two indexes. Existing rows, statuses and history are preserved.

### Safety

- Application emails are only sent to addresses published with an explicit
  apply-by-email instruction.
- No ATS submission API is used; public listing APIs are not treated as
  application permission.
- No scraping, login, CAPTCHA or anti-bot bypass, no portal automation, no
  LinkedIn/Naukri messaging, no credentials, OTPs or cookies collected.
- `rule_based` sending requires the `ENABLE AUTO APPLY` phrase, named families, a
  daily limit and a signature name, and still needs one explicit invocation.

### Testing

402 tests, all offline. New suites: `test_roles.py`, `test_email_routes.py`,
`test_apply.py`, `test_whatsapp.py`, `test_gmail_alerts.py`,
`test_hiring_posts.py` and `test_pipeline_e2e.py` (spec cases A–R).

## 1.2.0 — 2026-11-17

### Added

- **Gmail integration** (`careerpilot gmail status|connect|sync|revoke`,
  `/automation` status card, `POST /gmail/sync`): installed-app OAuth 2.0 with a
  dynamic loopback redirect and PKCE, scopes `gmail.send` and `gmail.readonly`.
  Tokens are stored outside the source tree with mode `0600`, refreshed on
  expiry, and revocable. No secret is ever printed or created automatically.
- **Approval-gated Gmail sending** (`careerpilot outreach send`, provider
  `gmail_api`) and a provider dispatcher (`careerpilot outreach providers`).
  Gmail is an additional provider; the SMTP implementation is unchanged and
  still selectable. Sending requires `--confirm SEND`, an approved draft, the
  `CAREERPILOT_GMAIL_SEND_ENABLED` flag, a recipient and no unresolved
  placeholders.
- **Reply detection** (`careerpilot gmail sync`): only threads CareerPilot sent
  into are inspected; replies link the draft, set it to `replied` and are logged
  to `communication_log`. Message metadata and a short snippet are stored; bodies
  are not fetched.

### Database

- Schema **v4**: additive `gmail_message` table (message/thread ids, direction,
  header metadata, snippet) with indexes on `thread_id` and `draft_id`. No
  destructive change; existing rows and statuses are untouched.
- `backup` now covers `application_prep` and `gmail_message`.

## 1.1.0 — 2026-11-17

Completes the four gaps found in the specification audit. No Resume Harness
changes, and no OAuth or email-sending code was added.

### Added

- **Dashboard preferences editor** (`/settings`, `careerpilot preferences show|edit`):
  India-first locations, target roles, work modes, experience band and
  posted-date window, validated and persisted through the existing preference
  service.
- **Alert feed management** (`/feeds`, `careerpilot sources feed ...`): add, list,
  enable, disable, remove, test and scan candidate-supplied RSS/Atom feeds.
  Feed URLs stay private; no login, scraping or CAPTCHA bypass is involved.
- **Application preparation assistant** (`careerpilot applications prepare|prep|reviewed`,
  `/applications/{id}/prepare`): checklist, document gaps, likely questions with
  evidence-grounded outlines, and an explicit `REVIEWED` acknowledgement. It
  never submits an application.
- **Advanced job filters**: employment type, posted-date window, and repeated
  skill filters with `any`/`all` matching, in the query layer, the CLI and `/jobs`.

### Changed

- `careerpilot jobs list` accepts `--mode`, `--employment-type`, `--posted-since`,
  `--posted-within-days`, `--skill` (repeatable), `--skill-mode` and `--role`.
- `--json` is accepted after job, feed, application-preparation and preference
  subcommands, not only before them.

### Fixed

- Re-saving preferences with untouched locations no longer stringifies the stored
  location dictionaries.
- The seeded `feeds` source placeholder is no longer listed as a registered feed.

### Database

- Schema v3 adds `application_prep`. The migration is additive and existing
  records are preserved.

## 1.0.0 — 2026-11-17

First complete release. Independent of the Resume Harness; connected only by a
read-only profile projection and a manual job-packet handoff.

### Added

- **Configuration:** YAML settings/sources/companies, `.env` secrets, bootstrap
  script with generated password and session secret.
- **Database:** SQLite schema v2 with migrations, audit events, preferences,
  scan history, scheduler state, and all domain tables.
- **Discovery:** Greenhouse, Lever, Ashby, official careers pages (JSON-LD +
  anchor fallback), RSS/Atom alert feeds, and permission-based manual import.
- **Filtering:** word-boundary role title gate, exclusion tokens, India-first
  location scope, 1–3 year secondary experience band, no salary filter.
- **Normalisation:** HTML sanitisation, work mode, country, experience, salary,
  dedupe key, fingerprint, injection flags.
- **Deduplication:** canonical key, canonical URL, and fuzzy company/title/
  location/description matching with merge updates.
- **Requirements:** deterministic curated skill/certification catalogue, no
  guessing of unknown terms.
- **Matching:** transparent weighted score, verdicts, evidence, transferable
  skills, missing items, concerns, disclaimer, persisted breakdown.
- **Companies and recruiters:** bounded public research, no guessed contacts.
- **Tracker:** forward-only lifecycle, duplicate prevention, events, notes,
  follow-ups, kanban, stats, rejection-gap analysis.
- **Resume handoff:** job packet JSON/Markdown, private files, verified resume
  reference attachment.
- **Outreach:** draft-only generation, approval gate, `.eml` export, manual-send
  recording, reply logging, SMTP sending blocked by default.
- **Interviews:** preparation generation and answer evaluation.
- **Skills:** demand/gap analysis and monthly report.
- **Reports and notifications:** daily digest, monthly report, overview,
  dashboard and desktop notifications.
- **Scheduler:** daily 08:30 Asia/Kolkata run, lock, dry run, systemd user units,
  explicit enable/disable confirmation.
- **Backup:** verified ZIP backup, restore with safety backup, JSON export,
  delete with exact confirmation.
- **Security:** loopback dashboard, PBKDF2 password hashing, signed sessions,
  CSRF, login rate limiting, SSRF guard, redaction, private file modes.
- **Dashboard:** 20 authenticated templates, all core workflows, JSON API,
  health endpoint.
- **CLI:** init, doctor, config-check, status, sources, jobs, companies,
  recruiters, applications, resume, outreach, interviews, skills, reports,
  profile, backup, scheduler, dashboard.
- **Documentation:** README plus 13 documents.
- **Tests:** 157 offline tests across text utilities, URLs, normalisation,
  connectors, matching, requirements, tracker, outreach, security, scheduler,
  handoff, web, and the Resume Harness projection.

### Fixed during development

- Salary parsing: `6-9 LPA` ranges, rupee/lakh formats, and monthly stipends;
  large amounts are no longer multiplied twice.
- Experience parsing: month-based internships are recognised.
- Title normalisation no longer strips seniority words before matching.
- `sanitize_text` length cap is exact within the ellipsis suffix.
- Requirement extraction keeps canonical skill names (`Linux administration`,
  `Containers`) rather than raw aliases.
- Resume Harness projection keeps the candidate name while still stripping
  contact fields.
- `job.source` counts are allowed by the database count allow-list.
- `status` command added for a single-glance platform summary.

### Known limitations

- Email sending is unconfigured and blocked by design.
- No application submission exists.
- Automation is disabled until explicitly enabled.
- Scheduler activation and SMTP require human approval.
- Company research may hit HTTP 429 on aggressive sites.
- At-rest encryption is not implemented; the data directory relies on OS
  permissions.

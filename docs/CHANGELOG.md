# Changelog

All notable changes to CareerPilot AI.

## Unreleased — 2026-11-26

The digest now proves it was delivered, and no application goes out with a
generic resume.

### Added

- **Per-job resume rule.** `apply.tailored_resume_required` (default on) blocks
  a send unless the resume was built for that posting: `application.resume_ref`
  (written by `careerpilot resume generate`) or
  `apply.resume_jobs_dir/<job_id>.pdf`. The role-family library is no longer a
  silent fallback, and the block reason names the two commands that build one.
- **More boards and keywords.** Verified India-bearing Greenhouse boards
  (Rubrik, Wiz, Abnormal Security) and six more Workable search keywords.

### Fixed

- **A rejected WhatsApp message looked like a successful send.** The old check
  only looked for the text in the thread, and `#main` includes the composer, so
  a bubble WhatsApp marked "Something went wrong" (or one still sitting in the
  box) passed. The check now reads the receipt (`Sent`/`Delivered`/`Read`) and
  treats `fail-container` as a failure, retries a rejected part once, and
  refuses to send when the chat header is not the configured number.
- **The digest was 25,000 characters in 11 parts, which WhatsApp throttles.**
  `notifications.whatsapp_max_jobs` (12) and `notifications.whatsapp_max_chars`
  (3000) cap it at one or two parts, with a pointer to the dashboard.

## Unreleased — 2026-11-23

Publish-ready: one-command install, a recorded demo, and a schedule that follows
the machine instead of a fixed clock.

### Added

- **`./install.sh`.** Creates `.venv`, installs the package from `pyproject`,
  writes `.env` with generated secrets, initialises the data directory and runs
  `doctor`. `--browser` also installs Playwright and Chromium.
- **`pyproject.toml` build metadata.** `setuptools` build backend, package
  discovery for `careerpilot*` and `integrations*`, so `pip install -e .` works
  and the `careerpilot` console script is installed.
- **Offline demo.** `scripts/demo.sh` runs init, doctor, sample import, job list,
  policy, schedule and digest against a throwaway data directory;
  `scripts/record-demo.sh` records it to `docs/demo/careerpilot-demo.mp4` in an
  X virtual framebuffer. `demo/sample-jobs.json` is the sample input.
- **`docs/PROJECT_REPORT.md`.** Current pipeline, the manual class and the safety
  gates, with the 2026-11-23 verification numbers.

### Changed

- **Scheduler runs when the machine is available.** `scheduler.mode:
  when_available` (default) makes the timer tick hourly; the run starts on the
  first tick at or after `last_success + scheduler.min_interval_hours` (24h), so
  a laptop that was off at a fixed hour still catches up. The timer passes
  `--respect-interval`; a hand-run `scheduler run` always runs immediately.
  `mode: daily` keeps the old fixed-time behaviour. `status` reports `mode`,
  `due_at` and an honest `next_run`.
- The WhatsApp `mailto:` subject uses the stored contact name instead of a
  hardcoded one; test fixtures use a placeholder number; resume paths in
  `config/settings.yaml` are now `~/...`.
- `scripts/bootstrap.sh` writes the current `$USER` as the dashboard username.

### Fixed

- **A half-loaded WhatsApp Web dropped the daily digest.** The run opened the
  chat, the composer had not mounted yet, and delivery failed with "the chat
  opened but the message box did not appear" — the digest stayed on the
  dashboard only. Opening the chat is now retried up to three times with a
  page reload between attempts, and the error names the chat that failed.
  `tests/test_whatsapp_web.py` covers the retry, the re-typed number and the
  clear failure after the last attempt.

### Added

- **Certification questions are answered from a verified list.**
  `apply.certifications` holds the certificates the candidate really holds. A
  form asking "which of the following do you have?" now has exactly those ticked
  — matched by full name, bracketed acronym, or two words from the name — and
  every other option, including one the candidate does not hold (OSCP, CISSP),
  is left untouched. With no configured list nothing is ticked.

### Changed

- **The ATS daily cap can be removed.** `apply.ats.daily_limit: 0` means no cap;
  the score floor, the 12-hour cooldown, the provider allow-list and the
  published-email rule still gate every submission. A positive value keeps the
  old behaviour. The separate email-application cap (`apply policy
  daily_limit`) is unchanged and still needs its own confirmation phrase.

## 2.1.0 — 2026-11-18

The Python backend now has a real, read-only LinkedIn link. MCP stays the
agent path; the backend uses Composio's REST API with a project API key.

### Added

- **`careerpilot/linkedin_backend.py`.** Two credential paths, chosen by prefix:
  a project key (`ak_...`) calls Composio's REST API
  (`POST /api/v3/tools/execute/{tool_slug}`); a workspace consumer key
  (`ck_...`) speaks the MCP endpoint (`connect.composio.dev/mcp`) and wraps the
  read in `COMPOSIO_MULTI_EXECUTE_TOOL`. Only sanitised facts are recorded. The
  key comes from `COMPOSIO_API_KEY` or
  `~/.config/careerpilot/composio_api_key` (`0600`), is never stored in the
  database, and is redacted from errors.
- **Read-only allow-list.** 16 LinkedIn `read` slugs. A write slug is refused
  before any HTTP request; the paid `job_search` tools are excluded so the
  backend cannot spend credits. No retries.
- **Key-kind guidance.** A `uak_...` user key is refused with the header it
  would need, and an unrecognised key names the two accepted formats.
- **CLI.** `linkedin backend-status` (offline), `linkedin backend-connect`
  (discover account + `WHO_AM_I`), `linkedin backend-test` (one profile read).
  Backend successes pass through the same `record-live-test` gate.
- **Dashboard.** `linkedin status` and `/connections` show
  `connected via Composio REST API (read-only)` separately from the MCP state;
  the Composio row reports `backend_mcp_calls` and `backend_rest_calls`.

### Safety

- `tests/conftest.py` points every test at a nonexistent key file and clears
  `COMPOSIO_API_KEY`, so the suite can never use the operator's real key.
- Backend calls are explicit only; nothing is scheduled or polled.

### Tests

- 612 passed. New file `tests/test_linkedin_backend.py` covers key sources and
  masking, write/paid/unknown slug refusal before any request, REST account
  discovery, the MCP consumer-key transport over SSE, secret-free storage,
  error redaction, offline status, and both dashboard rows.

## 2.0.6 — 2026-11-18

LinkedIn OAuth completed and the capability table closed out with real results.
Two rows are `BLOCKED` by the provider, not by missing code, and the dashboard
now shows the provider's own error instead of hiding it.

### Added

- **Failed live tests are recorded and surfaced.** `careerpilot linkedin
  record-live-test` accepts `ok: false`; `status` reports the row as `BLOCKED`
  with the tool's error in `detail` and in `missing`. A later success for the
  same capability replaces the failure.
- **Third-party job reads catalogued.** `JOB_SEARCH_JOBS_API_LINKEDIN_SEARCH_JOBS`
  and `JOB_SEARCH_JOBS_API_LINKEDIN_GET_JOB` are recorded with
  `auth=composio_instant` and `paid=true`, so job rows can never look like the
  candidate's LinkedIn grant.
- **Platform row honesty.** `overall_state` is `LIVE_TESTED` only when every read
  row is live; otherwise the LinkedIn row reads `PARTIALLY_AVAILABLE`.

### Changed

- `connections.py` LinkedIn action text now names the blocked rows and the
  `job_search` credit requirement instead of saying job discovery is only
  alert-based.

### Verified against the live account

- `LINKEDIN_WHO_AM_I` and `LINKEDIN_GET_MY_INFO` succeed (identity, profile).
- `LINKEDIN_GET_POST_CONTENT` returns `403 Forbidden` for three real public
  posts (`ugcPost` and `share` URNs): LinkedIn limits member-post reads to
  approved partners.
- `JOB_SEARCH_*_LINKEDIN_*` is refused before reaching the provider: the
  Composio instant wallet is out of credits (~$0.0002 per funded call).

### Tests

- 599 passed. New cases cover a failed read blocking its row with the reason, a
  paid job tool that refused reading `BLOCKED` not `CONNECTED`, and a later
  success clearing the block.

## 2.0.5 — 2026-11-18

LinkedIn over the Composio MCP gateway, limited to capabilities the real
catalogue and the real account actually support. No LinkedIn token, cookie or
password is stored; the Python backend never calls MCP.

### Added

- **Composio MCP in OpenCode.** `composio` is a global remote server
  (`https://connect.composio.dev/mcp`) in the OpenCode V2 `mcp.servers` object.
  OAuth credentials stay outside the config, which is parsed and validated.
- **Real LinkedIn catalogue.** 29 tools recorded: 16 read (identity, member and
  company profile, one post by URN, reactions, media metadata, Marketing API
  targeting) and 13 write (post, article share, video post, comment, delete,
  image/document/video upload). No job-search, job-details, messaging or
  application tool exists in the LinkedIn toolkit, so none is claimed.
- **`careerpilot linkedin`.** `status` reports nine independent states; the
  agent hands over only sanitised, verified facts with `record-connection`,
  `record-catalog` and `record-live-test`. A live test is refused unless the tool
  is in the catalogue and classified `read`, and a success needs evidence.
- **Safe imports.** `linkedin import-post` stores a hiring post the candidate
  supplied; `linkedin import-job` records a LinkedIn job with an explicit title
  and company and never fetches LinkedIn.
- **Dashboard.** LinkedIn now shows per-capability states instead of one
  "alert/manual" label; a separate Composio MCP service row reports the gateway
  and the backend/agent split.
- **`docs/LINKEDIN_COMPOSIO.md`.** The two links, the verified catalogue, the
  scope warning, the commands and the limits.

### Fixed

- `hiring_posts.record_post` accepts a `source_platform` (so a LinkedIn post is
  stored as `linkedin`) and derives a stable fallback URL from a SHA-256 digest
  instead of Python's per-process `hash()`.

## 2.0.4 — 2026-11-18

Naukri account integration built only from documented, authorised functions.
No candidate API was found or invented; credentials are never stored.

### Added

- **Official integration finding.** Naukri exposes no candidate API, candidate
  OAuth flow or documented self-service export. The only official API is a paid,
  employer-side partner key for publishing jobs (documented by Workable), which
  a candidate cannot use. `careerpilot naukri status` reports this and the
  supported local capabilities.
- **Official page access.** `careerpilot naukri open [account|applications|
  alerts|profile]` opens the official page in the candidate's own browser; no
  request is made by CareerPilot.
- **Profile export import.** `naukri import-profile --file P --confirm IMPORT`
  reads a candidate-supplied JSON/text/HTML/PDF profile export, keeps only
  labelled facts, drops password/OTP/cookie/token fields, stores the record
  privately in the data directory and never prints the values.
- **Application-history import.** `naukri import-applications --file P --confirm
  IMPORT [--dry-run] [--assume-applied]` reads CSV/TSV/JSON/saved HTML tables,
  matches rows to stored Naukri jobs by job id, URL then company + designation,
  and records the reported status as evidence. A row with no status and no
  applied date is skipped unless the candidate explicitly passes
  `--assume-applied`. Missing jobs are created only when the row has a real
  Naukri link or job id.
- **Verified full-JD import.** `naukri jd` checks company, designation, location
  and job id inside the supplied document before replacing an alert excerpt,
  then re-extracts requirements and re-scores the match. Alert markers are still
  refused.
- **Application notifications.** `gmail naukri-status [--dry-run]` classifies
  Naukri status mail as submitted/viewed/shortlisted/assessment/interview/
  rejected/unknown and updates exactly one matching application only when the
  message states the signal. Same-message replay is idempotent; marketing
  digests are never evidence.
- **Apply / Easy Apply preparation.** `naukri prepare JOB_ID [--resume]` creates
  the application record, stores the checklist and truthful answer outlines,
  keeps the official URL and marks submission as the candidate's own action.
  `naukri record` records the completed outcome; `APPLIED` needs submission
  evidence.
- Tracker helpers `import_application` (historical evidence) and `record_signal`
  (single notification, evidence-deduplicated, lifecycle-safe).
- `PARTIALLY_AVAILABLE` connection details for Naukri now name the supported
  candidate-side functions instead of saying only "alert/manual".

### Fixed

- `update_job_details` allowed a `salary_text` field that has no column in the
  `job` table; the allow-list now matches the schema.
- Direct submission evidence can move an application to `APPLIED` from
  `SHORTLISTED`, `RESUME_REQUESTED` or `RESUME_READY` instead of being rejected
  by the forward-only lifecycle.

## 2.0.3 — 2026-11-18

Rule-based application emailing, enabled on the candidate's explicit written
authorization. Still no email sent, no application submitted, no scheduler
enabled.

### Added

- **Strict auto-send gates.** A `rule_based` queue run now also requires a live,
  recently verified posting, a real job description (alert excerpts, short and
  truncated text are rejected), a JD-derived score, and a published address on
  the employer domain with medium/high confidence.
- **Real resume attachment.** Application emails carry the tailored resume as a
  PDF attachment. The file must exist, be a regular PDF under 8 MiB with a valid
  header; otherwise the application stays in manual review and nothing is sent.
  Only the Gmail API provider can carry the attachment.
- **`apply run --dry-run`** reports every candidate and its blocking checks
  without preparing, approving or sending anything.
- **`apply check --strict`** to inspect the automatic-send gates for one job.
- **`jobs update JOB_ID --file patch.json`** replaces an alert stub with the
  candidate-verified full posting text, re-extracts requirements and marks the
  posting verified. It refuses text that still contains an alert marker.
- **`jobs analyze --job-id JOB_ID`** re-scores a single job after its details change.
- **Naukri alert ingestion.** Real Naukri cards (title above the link, company
  and location below it) are parsed from the Gmail read-only alert stream. Each
  imported job keeps its original Naukri URL and job id, plus experience (the
  card label or the `N-to-M-years` range in the posting URL), salary and
  published date when the card literally shows them, and employment type when
  stated. The description stays a marked partial excerpt.
- Repeated cards are de-duplicated by posting path, so one digest that lists the
  same job several times, or the same job across several digests, yields one
  record. Re-importing refreshes a stored alert stub with newly parsed facts but
  never overwrites a candidate-supplied full description.
- `gmail alerts` now reports how many portal alerts are ready to import, which
  the dry run previously hid behind "Parsed 0".
- Bare Naukri salary bands ("3-4 Lacs PA", "50,000-1.25 Lacs PA", "Not disclosed")
  are recorded as published salary text instead of being ignored.
- Audit records for sent applications now include job id, company, title, source
  URL, recipient, score, resume reference, attachment name and message id.

### Fixed

- The documented activation command used a mode name that does not exist
  (`rule_based_auto_application_email`). The supported mode is `rule_based` with
  the phrase `ENABLE AUTO APPLY`; docs now match the code.
- Salary parsing treated an experience range ("0 to 5 years") as a salary band
  whenever the same card also mentioned "Lacs PA", producing bands like 0-5 lakh,
  and scaled a mixed range ("50,000-1.25 Lacs PA") to 5,000,000,000. Duration
  ranges are now removed before parsing and a rupee figure inside a lakh band is
  no longer multiplied.
- Role taxonomy missed real Indian titles such as "Cyber Security Intern",
  "Security Test Engineer", "Vulnerability Management Engineer" and
  "Vulnerability Assessment and Pen-testing Intern", so they could never be
  classified or queued. Titles added to `config/roles.yaml` and `search.roles`.

### Tests

- 507 passing. New `tests/test_auto_apply_gates.py` covers liveness/JD gates,
  alert-excerpt rejection, resume PDF validation, Gmail attachment encoding,
  queue dry run, daily limit and duplicate-send refusal.

## 2.0.2 — 2026-11-18

Local hardening pass. No new permissions, no email sent, no application
submitted, no recurring automation enabled.

### Fixed

- **Empty feed URL produced a confusing transport error.** The seeded `feeds`
  source placeholder was once health-checked as if it were a feed, leaving the
  stale error `blocked URL (empty URL)`. Feed URLs are now validated before any
  request, with an actionable message; blank/whitespace URLs create no record.
- **Empty feed registry is no longer reported as a failure.** `sources list`,
  `connections` and the dashboard show `not_configured` until a real feed URL
  exists. History is untouched.
- **Gmail send readiness was misreported.** `doctor` said "draft-only (SMTP not
  configured)" even when Gmail send was authorised and enabled. It now reports
  Gmail API readiness separately from the default provider.

### Added

- WhatsApp local preflight checks (numeric Phone Number ID, E.164 recipient,
  language, templates) and a `ready_to_send` field. A dashboard card on
  `/automation` shows the same state. No Meta credentials were invented.
- Documentation of the empty RSS registry and why no official Indian
  recruitment feed was added.
- Tests for blank feed URLs, no-network validation, empty-registry reporting
  and WhatsApp local validation.

### Verified

- 488 offline tests pass (was 480).
- Scheduler units installed and disabled; dry run succeeded (23 sources,
  0 failures, nothing stored).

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

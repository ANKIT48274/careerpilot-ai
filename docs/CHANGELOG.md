# Changelog

All notable changes to CareerPilot AI.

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

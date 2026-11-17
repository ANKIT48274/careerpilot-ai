# Database schema

SQLite database at `$CAREERPILOT_DATA_DIR/careerpilot.db`. All access goes
through parameterised `sqlite3` calls. Foreign keys are enabled and every
connection uses a busy timeout.

Schema version: **5**. Migrations are recorded in `schema_migrations` and applied
idempotently by `Database.initialize()`. Every migration is additive: no column
is dropped or rewritten, and existing statuses are preserved.

## Entity relationships

```
company 1─* company_research
company 1─* job
company 1─* recruiter_contact
job     1─* job_requirement
job     1─* job_match
job     1─1 application
application 1─* application_event
application 1─1 application_prep
application 1─* resume_handoff
application 1─* outreach_draft
application 1─* communication_log
application 1─* gmail_message
application 1─* interview
interview   1─* interview_answer
```

## Tables

### `schema_migrations`

| Column | Type | Notes |
| --- | --- | --- |
| `version` | INTEGER PK | Applied migration version |
| `applied_at` | TEXT | ISO timestamp |

### `job_source`

Configured connectors and health.

| Column | Notes |
| --- | --- |
| `id` | Stable source id (`greenhouse`, `lever`, ...) |
| `kind` | Connector type |
| `name`, `enabled`, `config_json` | Display and configuration |
| `health_status`, `last_checked_at`, `last_ok_at`, `last_error` | Health record |
| `created_at` | ISO timestamp |

### `company`

| Column | Notes |
| --- | --- |
| `id` | `com_...` |
| `name`, `normalized_name` | `normalized_name` is unique |
| `domain`, `website`, `careers_url`, `industry`, `hq` | Public facts |
| `locations_json`, `ats_kind`, `ats_token` | Search/board configuration |
| `notes`, `created_at`, `updated_at` | Bookkeeping |

Unique partial index on `(ats_kind, ats_token)` when a token is present.

### `company_research`

Bounded public-research facts: `company_id`, `source_url`, `source_title`,
`retrieved_at`, `last_verified_at`, `field`, `value`, `confidence`, `notes`.

### `job`

Normalised posting.

| Group | Columns |
| --- | --- |
| Identity | `id`, `company_id`, `company_name`, `title`, `department`, `dedupe_key` (unique), `fingerprint` |
| Location | `location`, `country`, `work_mode` |
| Requirements | `employment_type`, `exp_min`, `exp_max`, `exp_basis`, `education_requirement` |
| Content | `description`, `responsibilities`, `injection_flags_json`, `raw_json` |
| Dates | `published_date`, `deadline`, `discovered_at`, `last_verified_at` |
| Salary | `salary_min`, `salary_max`, `salary_currency`, `salary_period` |
| Links | `official_url`, `application_url`, `source_platform`, `source_url`, `source_job_ref` |
| State | `status`, `saved`, `ignored` |
| Audit | `created_at`, `updated_at` |

Salary columns stay `NULL` unless the posting publishes a figure.

### `job_requirement`

`job_id`, `kind` (`mandatory` / `preferred` / `certification`), `skill`.
Unique on `(job_id, kind, skill)`.

### `job_match`

Immutable score record per `(job_id, profile_revision)`.

| Column | Notes |
| --- | --- |
| `score`, `verdict`, `recommendation` | Result |
| `reasons_json`, `evidence_json`, `missing_json`, `transferable_json`, `concerns_json` | Explanation |
| `weights_json`, `breakdown_json` | Scoring audit trail (v2) |
| `created_at` | When scored |

### `recruiter_contact`

Public contact record: `company_id`, `job_id`, `name`, `designation`,
`department`, `email`, `email_domain_ok`, `mailbox_verified`, `phone`,
`profile_url`, `contact_page`, `source_url`, `source_type`, `verification`,
`confidence`, `retrieved_at`, `last_verified_at`, `notes`.
Unique on `(job_id, email, source_url)`. Unverified addresses are never guessed.

### `application`

One per job (`job_id` unique).

`id`, `job_id`, `company`, `title`, `job_url`, `deadline`, `resume_ref`,
`cover_letter_ref`, `recruiter_ref`, `applied_on`,
`submission_confirmation`, `status`, `next_follow_up`, `notes`, `created_at`,
`updated_at`.

Added in v5:

| Column | Notes |
| --- | --- |
| `application_route` | `email` when the application goes to a published address |
| `application_email` | The exact published address used, indexed |
| `gmail_message_id` | Gmail message id recorded on a successful send |
| `confirmation_evidence` | Human-readable confirmation, e.g. `Sent to careers@… via gmail_api` |

### `application_event`

Append-only history: `application_id`, `at`, `kind`, `note`.

### `application_prep`

One per application (`application_id` unique, v3). `id`, `status`
(`prepared` / `reviewed`), `checklist_json`, `questions_json`,
`missing_documents_json`, `notes`, `prepared_at`, `reviewed_at`. It stores
preparation only — no submitted application, attachment bytes or contact data.
Regenerating overwrites the same row and resets the review state.

### `resume_handoff`

`id`, `application_id`, `method`, `packet_path`, `status`, `rh_person`,
`rh_app_id`, `rh_output_ref`, `instructions`, `created_at`, `updated_at`.
Statuses include `packet_ready`, `reference_unverified`, `resume_ready`.

### `outreach_draft`

`id`, `application_id`, `kind`, `recipient_name`, `recipient_email`, `subject`,
`body`, `channel`, `status`, `created_at`, `approved_at`, `approved_by`,
`sent_at`, `send_method`, `eml_path`, `source_refs_json`.
Statuses: `draft`, `approved`, `exported`, `sent`, `replied`.

### `communication_log`

`application_id`, `draft_id`, `at`, `direction` (`outbound` / `inbound`),
`channel`, `summary`.

### `gmail_message`

Metadata for Gmail sends and detected replies. No message bodies or addresses
beyond the headers needed to link a reply are stored.

| Column | Notes |
| --- | --- |
| `id` | Autoincrement |
| `message_id` | Gmail message id, unique |
| `thread_id` | Gmail thread id, indexed |
| `draft_id`, `application_id` | Owning draft and application (nullable, cascade) |
| `direction` | `outbound` or `inbound` |
| `account` | Connected Gmail account that observed the message |
| `from_addr`, `to_addr`, `subject`, `received_at` | Header metadata |
| `snippet` | Short preview from the Gmail API, capped at 500 characters |
| `category` | `job_alert`, `application_sent` or `reply` (v5, indexed) |
| `recorded_at` | ISO timestamp |

### `interview`

`id`, `application_id`, `round`, `scheduled_at`, `mode`, `status`, `notes`,
`questions_json`, `created_at`.

### `interview_answer`

`interview_id`, `question`, `answer`, `scores_json`, `evaluated_at`.

### `skill_gap`

`window_start`, `window_end`, `skill`, `demand_count`, `required_count`,
`preferred_count`, `have`, `missing`, `category`, `recommendation`,
`created_at`.

### `notification`

`kind`, `title`, `body`, `created_at`, `read_at`, `channel`, `link`.

### `daily_report`

`report_date` (unique), `created_at`, `path`, `summary_json`.

### `scan_history`

`source_id`, `started_at`, `finished_at`, `status`, `jobs_seen`, `jobs_new`,
`jobs_updated`, `jobs_failed`, `error`, `duration_ms`.

### `audit_event`

`at`, `actor`, `action`, `entity`, `entity_id`, `detail_json`. Append-only
record of login, application changes, handoffs, outreach approvals/sends,
scheduler runs, backups, and deletions.

### `scheduler_state`

Single row (`id = 1`): `enabled`, `last_run_at`, `last_success_at`,
`last_error`, `last_duration_ms`, `missed_runs`, `updated_at`.

### `preference`

Key/value JSON store for search preferences, cached profile projection, and
scheduler preference. Values may contain candidate skills but never contact
details.

## Migration history

| Version | Change |
| --- | --- |
| 1 | Base schema (all tables above except the v2/v3 additions) |
| 2 | `job_match.breakdown_json` for the explainable score breakdown |
| 3 | `application_prep` for the application preparation assistant (checklist, questions, documents, review status) |
| 4 | `gmail_message` for Gmail send records and detected replies (message and thread ids, direction, metadata only) |

## Privacy notes

- The database lives outside the source tree.
- Contact fields from the Resume Harness projection are stripped before storage.
- The candidate's real contact details are not stored in CareerPilot; outreach
  bodies use `{{NAME}}` / `{{CONTACT}}` placeholders that are filled at manual
  send time.
- `backup create` copies the database plus handoffs, reports, drafts, and logs
  into a private ZIP with a manifest, verified after writing.

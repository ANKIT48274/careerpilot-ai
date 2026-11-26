# Configuration

CareerPilot separates **non-secret settings** (`config/*.yaml`) from **secrets**
(`.env`). Search preferences are seeded from YAML into SQLite and can be changed
later from the dashboard without editing YAML.

Never put secrets in `config/*.yaml`. Never commit `.env`.

## `config/settings.yaml`

### `app`

| Key | Default | Meaning |
| --- | --- | --- |
| `name` | `CareerPilot AI` | Display name |
| `timezone` | `Asia/Kolkata` | Reporting timezone |

### `search`

| Key | Default | Meaning |
| --- | --- | --- |
| `locations` | 28 India-wide entries | Ordered preference list; `label`, `city`, `region`, `country`, `remote`, `priority`. Covers every region plus `Anywhere in India` and `Remote (India)`; international search stays disabled |
| `roles` | 62 titles across 7 families | Flat discovery list generated from `config/roles.yaml`; keep both in sync |
| `work_modes` | onsite, hybrid, remote | Accepted work modes |
| `experience.primary_labels` | fresher, graduate trainee, entry-level, junior, associate, SOC L1 | Early-career signals |
| `experience.primary_max_years` | `1` | Primary experience ceiling |
| `experience.secondary_min_years` | `1` | Secondary band start |
| `experience.secondary_max_years` | `3` | Jobs above this are skipped |
| `experience.include_secondary` | `true` | Allow the 1–3 year band |
| `salary.min` / `salary.max` | `null` | No salary filter; published salary is only recorded |
| `freshness_days` | `60` | Freshness window |
| `max_jobs_per_source` | `500` | Per-board fetch cap |
| `title_filter_enabled` | `true` | Enable the title gate |
| `title_exclude_tokens` | long list | Senior/sales/hardware/manager/architect tokens that fail the gate |

### `matching`

| Key | Default | Meaning |
| --- | --- | --- |
| `weights.*` | 30/10/15/10/10/10/8/4/3 | Score weights; normalised to 100 |
| `mandatory_met_ratio` | `0.6` | Coverage threshold for a "met" mandatory set |
| `recommendation_thresholds.strong` | `75` | Strong verdict |
| `recommendation_thresholds.consider` | `55` | Consider verdict |
| `recommendation_thresholds.weak` | `35` | Weak verdict; below is poor |

### `matching_profile`

| Key | Default | Meaning |
| --- | --- | --- |
| `source` | `resume_harness` | `resume_harness` or `manual` |
| `person_slug` | `""` | Empty = auto-detect when exactly one person exists |
| `max_age_hours` | `24` | Cache lifetime for the projection |

### `company_research`

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | Public research on/off |
| `max_pages_per_company` | `2` | Bounded fetch count |
| `request_timeout_seconds` | `15` | Per-request timeout |
| `user_agent` | `CareerPilotAI/1.0 ...` | Honest identifying UA |

### `recruiter`

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | Public contact discovery |
| `allow_third_party_search` | `false` | Only official/public sources |
| `max_contacts_per_job` | `5` | Bound per job |

### `outreach`

| Key | Default | Meaning |
| --- | --- | --- |
| `mode` | `draft_only` | The only supported mode |
| `daily_limit` | `5` | Advisory manual-send cap |
| `require_approval` | `true` | Approval before export/send |

### `apply`

| Key | Default | Meaning |
| --- | --- | --- |
| `resume_library` | `{}` | role family -> absolute PDF path for rule-based sends |
| `resume_fallback` | empty | PDF used when the family has no entry (only when the tailored rule is off) |
| `tailored_resume_required` | `true` | block a send unless the resume was built for that posting |
| `resume_jobs_dir` | `~/Documents/resume/jobs` | per-job resumes, named `<job_id>.pdf` |
| `answers` | `{}` | truthful answers to recurring form questions, e.g. `current_ctc` |
| `ats.enabled` | `true` | allow the public-form auto-apply queue |
| `ats.submit` | `true` | click submit; `false` fills and stops |
| `ats.providers` | greenhouse, lever, ashby, workable | public form hosts that may be driven; other detected families stay manual |
| `ats.profile_dir` | `""` (data dir `browser-profile`) | one reusable Chrome profile; `off` disables it |
| `ats.handoff_seconds` | `0` | keep the window open this long so the candidate ticks a human check |
| `ats.min_score` | `55` | score floor for non-focus roles |
| `ats.focus_min_score` | `45` | score floor for the candidate's focus roles |
| `ats.daily_limit` | `10` | submitted forms per day |
| `ats.cooldown_hours` | `12` | one attempt per job in this window |
| `ats.headless` | `true` | run the browser without a window |
| `ats.timeout_seconds` | `90` | per-page timeout |

Every path must be an absolute PDF the candidate built through the resume
harness. The library only fills an empty `resume_ref`; it never overrides an
application that already points at a tailored file.

The ATS form needs a name, an email and a phone number. Those values live in
`<data_dir>/secrets/contact.json` (mode `0600`), built once with
`careerpilot contact init` from the records already held here (signature name,
connected Gmail address, own WhatsApp number, saved LinkedIn URL). They are
never part of this YAML file, never printed and never committed.

### `scheduler`

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | Never auto-enabled |
| `mode` | `when_available` | `when_available` ticks hourly and runs once `min_interval_hours` have passed; `daily` runs once at `time` |
| `min_interval_hours` | `24` | How long one successful run satisfies the schedule |
| `time` | `08:30` | Fixed run time, only used by `mode: daily` |
| `timezone` | `Asia/Kolkata` | Timer timezone |
| `retry_attempts` | `2` | Connector retries |
| `retry_backoff_seconds` | `20` | Retry backoff |
| `max_run_minutes` | `30` | Lock expiry |

### `notifications`

| Key | Default | Meaning |
| --- | --- | --- |
| `dashboard` | `true` | In-app notifications |
| `desktop` | `true` | `notify-send` when available |
| `email` | `false` | Email notifications are not configured |
| `whatsapp_web` | `false` | Local WhatsApp Web text to your own number (see `docs/WHATSAPP_WEB.md`) |

### `search` Workable keys

| Key | Default | Meaning |
| --- | --- | --- |
| `workable_search` | `true` | run the public Workable keyword search during a scan |
| `workable_keywords` | penetration tester, VAPT, AI security, security analyst | one search per keyword (falls back to the first four saved roles) |
| `workable_location` | `India` | location passed to the search |
| `workable_per_keyword` | `40` | results per keyword, fetched 20 at a time |

### `search` LinkedIn guest keys

| Key | Default | Meaning |
| --- | --- | --- |
| `focus` | junior pentest / VAPT / AI security | primary targets, see below |
| `linkedin_guest` | `true` | run LinkedIn's public guest job search during a scan |
| `linkedin_keywords` | VAPT, penetration tester, AI security, cyber security intern | one guest search per keyword |
| `linkedin_location` | `India` | location passed to the guest search |
| `linkedin_pages` | `1` | 25 cards per page |
| `linkedin_detail_limit` | `12` | description fetches per scan (bounded) |

No account, cookie or token is used; only the signed-out pages. See
`docs/SOURCES.md`.

### `search.focus` primary roles

The candidate's primary targets. A posting whose title matches one of the
`keywords` or belongs to one of the `families` is:

* always kept in the daily WhatsApp list, whatever its match score;
* listed first, under `FOCUS — ...`, with internships and junior titles ahead of
  the rest;
* still subject to every application gate (score, published email, resume).

The saved value lives in the `search` preference (`focus`), so changing it in
the dashboard or with `careerpilot preferences edit` wins over this file. Other
roles keep running as before; focus only changes order and inclusion.

### `security`

| Key | Default | Meaning |
| --- | --- | --- |
| `block_private_networks` | `true` | SSRF guard |
| `allowed_extra_hosts` | `[]` | Explicit exceptions (empty) |
| `max_response_bytes` | `32000000` | Hard response cap (Ashby/OpenAI is large) |
| `session_hours` | `12` | Dashboard session lifetime |
| `csrf_required` | `true` | CSRF on every POST |

## `config/roles.yaml`

The role taxonomy behind discovery gating, coverage reporting and the evidence
gates. Seven families, 62 titles:

| Family | Titles | Extra evidence required |
| --- | --- | --- |
| `offsec` | 16 | none |
| `web_api` | 7 | none |
| `network_security` | 6 | none |
| `ai_security` | 7 | none |
| `general_cyber` | 12 | none |
| `soc` | 7 | SIEM, alert triage, incident analysis, log analysis |
| `it_infra` | 7 | Windows, Linux, Active Directory, networking, DNS |

An evidence requirement is never auto-satisfied: a missing item is reported as a
gap and the application stops for human review. `careerpilot preferences
coverage` prints the counts; `careerpilot preferences coverage --apply` merges
the taxonomy titles and configured locations into the stored preferences without
removing the candidate's own entries.

A title matches on word boundaries, and the longest matching title wins, so
`Junior VAPT Engineer` classifies as `offsec` and `SoC Design Engineer` never
classifies as a security-operations role.

## `config/sources.yaml`

- `sources[]`: enabled connector registry (`greenhouse`, `lever`, `ashby`,
  `careers_page`, `feed`, `manual`).
- `boards.greenhouse/lever/ashby`: public board tokens. Tokens are public
  identifiers, not credentials.
- `ats_hosts`: hosts recognised by the URL importer.
- `restricted_platforms`: platforms that are never automated.

## `config/companies.yaml`

Seed company registry. Each entry has `name`, `domain`, `website`,
`careers_url`, `ats_kind`, `ats_token`, `industry`, `locations`, and
`target_roles`. Only public tokens and official URLs are stored.

## `.env`

| Variable | Required | Meaning |
| --- | --- | --- |
| `CAREERPILOT_DATA_DIR` | yes | Private data directory outside the source tree |
| `CAREERPILOT_DASHBOARD_USER` | no | Dashboard username (default `ankit`) |
| `CAREERPILOT_DASHBOARD_PASSWORD` | yes for dashboard | 10+ characters; placeholder rejected |
| `CAREERPILOT_SESSION_SECRET` | yes for dashboard | 16+ characters; signs session cookies |
| `CAREERPILOT_HOST` | no | Bind address (default `127.0.0.1`) |
| `CAREERPILOT_PORT` | no | Port (default `8765`) |
| `RESUME_HARNESS_DIR` | no | Harness path (default `~/resume-harness`) |
| `RESUME_HARNESS_PYTHON` | no | Interpreter (default `python3`) |
| `RESUME_HARNESS_PERSON` | no | Person slug; empty auto-detects |
| `CAREERPILOT_SMTP_*` | no | Sending is blocked unless all are set and approved |
| `CAREERPILOT_EMAIL_PROVIDER` | no | `none`, `smtp` or `gmail_api`; absent means SMTP when configured, else `none` |
| `CAREERPILOT_GMAIL_CLIENT_FILE` | no | Path to the downloaded Desktop-app OAuth client JSON |
| `CAREERPILOT_GMAIL_TOKEN_PATH` | no | Token file (default `$CAREERPILOT_DATA_DIR/secrets/gmail_token.json`, mode `0600`) |
| `CAREERPILOT_GMAIL_ACCOUNT` | no | Expected signed-in address; a mismatch stores nothing |
| `CAREERPILOT_GMAIL_SEND_ENABLED` | no | `true` allows `gmail_api` sending of approved drafts (default off) |
| `CAREERPILOT_WHATSAPP_ENABLED` | no | `true` enables the WhatsApp notifier (default off) |
| `CAREERPILOT_WHATSAPP_PHONE_ID` | with WhatsApp | Meta Cloud API phone-number id |
| `CAREERPILOT_WHATSAPP_TOKEN` | with WhatsApp | Meta Cloud API access token (never logged) |
| `CAREERPILOT_WHATSAPP_RECIPIENT` | with WhatsApp | Candidate's own number in E.164 form |
| `CAREERPILOT_WHATSAPP_TEMPLATE_DIGEST` | with WhatsApp | Approved daily-digest template name |
| `CAREERPILOT_WHATSAPP_TEMPLATE_ALERT` | with WhatsApp | Approved single-alert template name |
| `CAREERPILOT_WHATSAPP_TEMPLATE_LANG` | no | Template language code (default `en`) |

## Gmail (optional, off by default)

CareerPilot talks to the Gmail API through an installed-app OAuth flow: a
Desktop-app client, a one-shot loopback redirect on `127.0.0.1` and PKCE. It
requests exactly `gmail.send` and `gmail.readonly`.

Setup, performed by you, never automatically:

1. In Google Cloud project `careerpilot-ai-515016`, enable the Gmail API.
2. Create an OAuth client of type **Desktop app** and download the JSON.
3. Export `CAREERPILOT_GMAIL_CLIENT_FILE=/path/to/client_secret.json`.
4. Run `careerpilot gmail connect`. The URL is printed; consent happens in your
   browser and the redirect returns to the local listener.
5. Optionally set `CAREERPILOT_GMAIL_ACCOUNT` so a wrong-account sign-in fails
   closed.

The token is written atomically with mode `0600` inside
`$CAREERPILOT_DATA_DIR/secrets/` — outside the source tree and never committed.
`careerpilot gmail status` shows connection state without printing secrets.
`careerpilot gmail revoke` revokes the grant at Google and deletes the token.

Sending stays approval-based: a draft must be `approved`, `--confirm SEND` is
required, `CAREERPILOT_GMAIL_SEND_ENABLED=true` must be set, the draft needs a
recipient and no unresolved `{{PLACEHOLDER}}` tokens. SMTP remains available and
unchanged; choosing Gmail never removes the SMTP path.

Reply sync inspects only threads CareerPilot itself sent into. Message metadata
(ids, from/to/subject/date) and a short snippet are stored in `gmail_message`;
bodies are not downloaded.


The bootstrap script writes `.env` with mode `0600`. Reading the generated
password:

```bash
sed -n 's/^CAREERPILOT_DASHBOARD_PASSWORD=//p' .env
```

## Apply policy (stored preference)

The email-application policy lives in the `apply_policy` preference, not in YAML,
because it changes per candidate decision.

| Key | Default | Meaning |
| --- | --- | --- |
| `mode` | `approval_required` | `draft_only`, `approval_required` or `rule_based` |
| `enabled` | `false` | Required for `rule_based` sends |
| `allowed_families` | `[]` | Role families allowed in `rule_based` mode |
| `min_match_score` | `45.0` | Score floor, 0–100 |
| `daily_limit` | `10` | Sends per day in `rule_based` mode, 0–100 |
| `require_published_email` | `true` | Only published application addresses may be used |
| `signature_name` | `""` | Public name used to sign emails; contact details stay out |
| `contact_lookback_days` | `30` | Duplicate-recipient window |
| `template_kind` | `application_email` | Outreach template used for the draft |

See `docs/APPLICATIONS.md` for the full gate list.

## Editing search preferences

Preferences live in the database, not in YAML. Two supported paths:

- **Dashboard:** `/settings` edits locations, target roles, work modes, the
  experience band and the posted-date window. Input is validated before it is
  saved; invalid values are rejected with a message and nothing is written.
- **CLI:** `careerpilot preferences show` prints the current record (add `--json`
  for machine output). `careerpilot preferences edit --file prefs.json` merges a
  JSON object; accepted keys are `locations` (list of labels or newline text),
  `roles`, `work_modes` (`onsite`, `hybrid`, `remote`), `experience`
  (`primary_labels`, `primary_max_years`, `secondary_min_years`,
  `secondary_max_years`, `include_secondary`) and `freshness_days` (1–365).

These are search settings, never candidate qualifications. A location label is
parsed into `city` / `region` / `country` only from what the label says; an
unrecognised country stays empty instead of being assumed to be India.

## Alert feeds

Candidate-supplied RSS/Atom job alerts are stored as `job_source` rows of kind
`feed` with the URL inside `config_json`. The URL is private data.

- Dashboard: `/feeds` — add, test, scan, enable, disable and remove.
- CLI: `careerpilot sources feed add|list|test|scan|enable|disable|remove`.

Only public `http(s)` URLs are accepted; private network addresses and
credential-bearing URLs are rejected. `test` fetches a few entries and updates
health; `scan` runs the normal normalise/dedupe/store path for that feed alone.
The seeded `feeds` source row is a placeholder with no URL and is not treated as
a registered feed. CareerPilot never logs in to a job platform or bypasses a
CAPTCHA to obtain a feed.

## Preference precedence

1. Values stored in the database `preference` table (dashboard/CLI changes).
2. Seed values from `config/settings.yaml` on first run.
3. Built-in defaults.

Changing `config/settings.yaml` does not overwrite explicit database
preferences. Use the dashboard or reset the relevant preference if you want the
YAML seed to apply again.

# Architecture

## Design goals

1. **Independent.** CareerPilot AI is a separate project with its own database,
   configuration, and lifecycle. It never edits Resume Harness code, skills,
   configuration, schema, or data.
2. **Truthful.** Candidate evidence is projected from the Resume Harness
   profile. Matching reports real gaps and never invents skills, dates,
   employers, metrics, or contacts.
3. **Local and safe.** The dashboard binds to loopback, data is private,
   outreach is draft-only, and no external action happens without human
   approval.
4. **Explainable.** Every match point is attributable to a weighted category,
   and every missing requirement is listed.

## Component map

```
                    ┌──────────────────────────────┐
 config/*.yaml ───► │ careerpilot.config           │
 .env (secrets)     └──────────────┬───────────────┘
                                   │
        ┌──────────────────────────┼──────────────────────────┐
        ▼                          ▼                          ▼
 ┌─────────────┐          ┌────────────────┐          ┌──────────────┐
 │ connectors  │          │ scan / filters │          │ matching     │
 │ Greenhouse  │──jobs───►│ dedupe, store  │──jobs───►│ requirements │
 │ Lever       │          │ SQLite         │          │ score/gaps   │
 │ Ashby       │          └────────────────┘          └──────┬───────┘
 │ careers     │                                              │
 │ feeds       │                                              ▼
 │ manual      │                                     ┌────────────────┐
 └─────────────┘                                     │ tracker / CRM  │
                                                     │ outreach draft │
 ┌──────────────────────┐                            │ interviews     │
 │ resume_harness       │◄──── job packet ───────────│ skills/reports │
 │ read-only projection │      (manual handoff)      └────────────────┘
 └──────────────────────┘                                     │
        ▲                                                     ▼
        │                                            ┌────────────────┐
        └──── profile evidence ──────────────────────│ FastAPI + CLI  │
                                                     └────────────────┘
```

## Data flow

1. **Seed.** `config/settings.yaml`, `config/sources.yaml`, and
   `config/companies.yaml` seed sources, companies, and candidate search
   preferences into SQLite.
2. **Discover.** `scan_jobs()` calls each enabled connector, applies the title
   gate, normalises postings, filters out out-of-scope locations and
   over-experienced roles, deduplicates, and stores jobs plus extracted
   requirements.
3. **Project evidence.** `load_evidence()` reads a 24-hour cached projection,
   otherwise calls the read-only Resume Harness connector, otherwise falls back
   to a manual projection file, otherwise to a stale cache. Contact fields are
   stripped defensively.
4. **Match.** `analyze_job()` extracts requirements (if not stored), scores the
   job, saves an immutable match record keyed by job and profile revision, and
   surfaces direct, transferable, and missing evidence.
5. **Act.** The tracker creates an application, records notes and follow-ups,
   and enforces a forward-only lifecycle. The handoff writes a job packet; the
   harness produces a resume manually; the returned reference is attached.
6. **Report.** Daily/monthly reports, notifications, skill gaps, and dashboard
   views are generated from stored data only.

## Modules

| Module | Responsibility |
| --- | --- |
| `config.py` | Loads `.env` and YAML; typed accessors; project paths |
| `db.py` | SQLite connection, schema v5, migrations, audit helper |
| `models.py` | Data contracts and skill alias matching |
| `textutil.py` | Sanitisation, HTML-to-text, experience/salary parsing, work mode, country, injection flags |
| `urls.py` | SSRF validation, canonical URLs, import safety |
| `normalize.py` | Raw posting → normalised job (dedupe key, fingerprint, salary, country) |
| `requirements.py` | Deterministic skill/certification/extraction from catalogue |
| `matching.py` | Weighted score, verdict, evidence, gaps, concerns |
| `store.py` | Job/company/preference persistence, search, flags |
| `dedupe.py` | Duplicate detection by canonical key, URL, and fuzzy identity |
| `scan.py` | Orchestration, filters, retries, source health |
| `companies.py` | Company registry and public research (bounded) |
| `recruiters.py` | Public recruiter contact discovery (no guessing) |
| `tracker.py` | Application CRM, events, follow-ups, stats |
| `outreach.py` | Draft generation, approval, `.eml` export, manual-send record |
| `interviews.py` | Preparation and answer evaluation |
| `skills.py` | Skill-demand and gap analysis |
| `reports.py` | Daily digest, monthly report, overview counters |
| `notify.py` | Dashboard and desktop notifications |
| `scheduler.py` | Daily orchestration, lock, systemd units, status |
| `backup.py` | Verified backup, restore, export, delete |
| `security.py` | Password hashing, sessions, CSRF, redaction |
| `profile.py` | Projection source priority and cache |
| `roles.py` | India-first role taxonomy, classification, evidence gates |
| `email_routes.py` | Published application-address extraction and recording |
| `apply.py` | Email application modes, eligibility gates, prepare/approve/send, queue |
| `hiring_posts.py` | Candidate-supplied hiring post parsing and recording |
| `source_matrix.py` | Per-source capability matrix and summary |
| `whatsapp.py` | Optional Meta Cloud API template notifications |
| `gmail/` | OAuth, client wrapper, gated send, reply sync, alert ingestion |
| `web/app.py` | FastAPI dashboard and JSON API |
| `integrations/resume_harness/` | Read-only connector, projection, handoff |

## Matching model

Weights are configurable in `config/settings.yaml` and normalised to 100:

| Category | Default weight |
| --- | --- |
| Mandatory skills | 30 |
| Preferred skills | 10 |
| Professional experience | 15 |
| Projects | 10 |
| Certifications | 10 |
| Experience requirement | 10 |
| Location | 8 |
| Work mode | 4 |
| Freshness | 3 |

The output contains the score, verdict (`strong` / `consider` / `weak` /
`poor`), recommendation, per-category breakdown, evidence lines, missing items,
transferable skills, and concerns. The disclaimer is always included: this is a
CareerPilot relevance score, not an ATS score and not a prediction of an
employer decision.

## Application lifecycle

```
DISCOVERED → ANALYZED → SHORTLISTED → RESUME_REQUESTED → RESUME_READY
→ APPLICATION_READY → USER_APPROVED → APPLIED → FOLLOW_UP → INTERVIEW
→ TECHNICAL_ROUND → HR_ROUND → OFFER → CLOSED
```

`REJECTED`, `WITHDRAWN`, and `CLOSED` are terminal and reachable from any state.
`APPLIED` requires a reliable submission confirmation; CareerPilot never marks
an application as submitted on its own.

## Scheduler flow

`run_daily()` takes a lock, scans sources, analyses new jobs, researches a
bounded number of companies, looks up public recruiters for the top matches,
writes the daily digest, updates scheduler state, and creates a notification.
A dry run stops after the scan and writes nothing. Automation is off until the
explicit `ENABLE SCHEDULER` confirmation.

## Boundaries

- CareerPilot never writes to `~/resume-harness`.
- CareerPilot never reads `contact.json`, `contact-form.txt`, or generated
  documents from the harness.
- CareerPilot never submits applications or sends email by default.
- Restricted platforms are refused by the importer.

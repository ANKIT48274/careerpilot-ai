# Testing

## Run the suite

```bash
cd ~/careerpilot-ai
python3 -m pytest
# quiet:
python3 -m pytest -q
# one file:
python3 -m pytest tests/test_matching.py -q
```

The suite is fully offline. No test contacts a real job board, sends email,
submits an application, or touches the real `~/careerpilot-data` directory or
the Resume Harness. Connector tests use `httpx.MockTransport`; SSRF tests stub
DNS resolution; Gmail tests inject a fake client that records raw messages
instead of calling the API; WhatsApp tests inject an `httpx.MockTransport`.

`tests/test_pipeline_e2e.py` walks the whole pipeline with mock jobs: six role
families stored and classified, a published application email extracted and
verified, a hiring post parsed and recorded, a Resume Harness packet written, an
email draft prepared and approved, a send performed against a fake Gmail client,
the duplicate blocked, the message id recorded, a recruiter reply detected, the
tracker updated, WhatsApp status reported and the dashboard rendered. Nothing
leaves the machine.

Latest run: **617 passed** (2026-11-18).

## Coverage by area

| File | Area |
| --- | --- |
| `tests/test_textutil.py` | Experience/salary parsing, work mode, country, HTML, injection, slug/title |
| `tests/test_urls.py` | SSRF rejections, DNS rebinding, canonical URLs |
| `tests/test_normalize.py` | Normalisation and storage, flags, preference seeding |
| `tests/test_dedupe.py` | Canonical key, canonical URL, company/title/location, description similarity |
| `tests/test_connectors.py` | Greenhouse/Lever/Ashby/careers parsing, manual import, restricted hosts, title gate |
| `tests/test_matching.py` | Score bounds, breakdown, evidence, gaps, salary/experience concerns, persistence |
| `tests/test_requirements.py` | Mandatory vs preferred, certifications, years, title keywords, no guessing |
| `tests/test_tracker.py` | Creation, duplicate prevention, lifecycle, confirmation, follow-ups, stats |
| `tests/test_outreach.py` | Draft-only default, approval gate, editing rules, `.eml` export, send blocked, replies |
| `tests/test_security.py` | Password hashing/strength, sessions, tampering, CSRF, redaction |
| `tests/test_scheduler.py` | Disabled default, next run, confirmation phrases |
| `tests/test_handoff.py` | Packet contents, private files, handoff reuse, reference verification |
| `tests/test_web.py` | Auth redirects, login, cookie flags, CSRF rejection/acceptance |
| `tests/test_preferences.py` | Location parsing, preference validation, persistence, CLI editor |
| `tests/test_feeds.py` | Feed add/list/toggle/remove, single-feed test, scan pipeline, dry run, scope filter |
| `tests/test_application_prep.py` | Checklist, document gaps, question outlines, no submission, `REVIEWED` gate |
| `tests/test_roles.py` | Role taxonomy counts, word-boundary classification, longest-title wins, evidence gates, coverage merge |
| `tests/test_email_routes.py` | Address extraction, mailbox classification, explicit-instruction requirement, domain confidence, dedupe, idempotent recording |
| `tests/test_auto_apply_gates.py` | Strict liveness/JD gates, resume PDF validation, Gmail attachment, queue dry run, daily limit, duplicate send |
| `tests/test_job_update.py` | Candidate-supplied job detail patch, alert-marker rejection, requirement refresh, audit trail |
| `tests/test_naukri_ingest.py` | Real Naukri card layout, repeated-link de-duplication, experience from the URL, alert-stub refresh |
| `tests/test_naukri_integration.py` | No-API report, official page open, profile/application export imports, credential redaction, verified full-JD import and re-score, notification classification and dedupe, Easy Apply preparation |
| `tests/test_linkedin_backend.py` | Backend link: key file/env and masking, write/paid/unknown slug refusal before any request, REST account discovery, MCP consumer-key transport (SSE, initialize, write-slug refusal), secret-free storage, error redaction, offline status, dashboard rows |
| `tests/test_linkedin_integration.py` | OpenCode V2 MCP parsing, duplicate/disabled server handling, catalogue read/write validation, secret redaction, OAuth-gated states, live-test gating, failed-read blocking, paid-job-tool honesty, dashboard honesty, LinkedIn post/job imports |
| `tests/test_apply.py` | Mode validation, `ENABLE AUTO APPLY` phrase, eligibility gates, prepare/approve/send, duplicates, queue guards |
| `tests/test_hiring_posts.py` | Post parsing, missing facts stay missing, non-application addresses, recording, untrusted-text flags |
| `tests/test_alert_parse.py` | Portal alert parsing: portal detection, block extraction, title/company disambiguation, HTML bodies, injection safety |
| `tests/test_connections.py` | Connection matrix honesty, status vocabulary, dashboard page and JSON API |
| `tests/test_resume_generate.py` | Headless harness prepare/generate with a scripted runner, file verification, failure paths |
| `tests/test_gmail_verify.py` | Gmail read vs send capability, client-file validation, broken token |
| `tests/test_gmail_alerts.py` | Alert query, dry run, restricted portals never fetched, import cap, message category, failure isolation |
| `tests/test_whatsapp.py` | Disabled default, credential/template gates, template payload, mocked transport, token never echoed |
| `tests/test_pipeline_e2e.py` | Spec cases A–R over mock jobs: discovery, routes, handoff, draft, controlled send, duplicate, reply, tracker, dashboard |
| `tests/test_job_filters.py` | Employment type, posted-since, any/all skill matching, CLI flags |
| `tests/test_web_features.py` | Preferences page, feeds page and actions, preparation routes, filter UI |
| `tests/test_gmail.py` | OAuth client validation, token perms, connect/account mismatch, revoke, send gates, duplicate-send refusal, reply sync idempotency, provider dispatch, CLI and dashboard state |
| `integrations/resume_harness/tests/test_projection.py` | Projection, contact stripping, month maths, read-only command guard |

## Test fixtures

`tests/conftest.py` provides:

- `settings`: a temporary data directory plus test credentials, with
  `RESUME_HARNESS_DIR` pointed at a missing path so no harness is touched.
- `db`: an initialised database with seeded sources, companies, and preferences.
- `make_job`: a factory for `DiscoveredJob` objects.

Every test runs with an isolated temporary directory, so real data is never
modified.

## What is intentionally not tested automatically

- Live connector availability (covered by `sources test`, which is manual and
  rate-limited).
- Sending email (blocked by design).
- systemd timer activation (requires explicit approval).
- Real Resume Harness CLI calls (would read the candidate's machine state).

## Adding tests

- Put offline tests in `tests/`.
- Mock `httpx` transports rather than patching network libraries globally.
- Never write to the real data directory; use the fixtures.
- Assert safety properties explicitly: no send, no submission, no harness write,
  no invented facts.

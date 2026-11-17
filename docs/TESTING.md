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
DNS resolution.

Latest run: **270 passed**.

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

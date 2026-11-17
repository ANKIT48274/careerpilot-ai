# Final test report

Date: **2026-11-18** (Asia/Kolkata).

## Baseline vs final

| Metric | Baseline (start of run) | Final |
| --- | --- | --- |
| Git commit | `7b801e4` | see the commit created with this report |
| Package version | 1.3.0 | **2.0.0** |
| Database schema | v5 | v5 (unchanged, no migration needed) |
| Tests passing | 402 | **480** |
| Tests failing | 0 | **0** |
| Offline-only | yes | yes (no test touches the network, the real DB or the harness) |

```
$ python3 -m pytest
480 passed, 35 warnings in 39.96s
```

The only warnings are Starlette's per-request-cookie deprecation notices in the
web tests. They are pre-existing and do not affect behaviour.

## Lint and build

| Check | Result |
| --- | --- |
| `python3 -m compileall -q careerpilot integrations scripts` | exit 0 (no syntax errors) |
| Import check of every new module | ok |
| Packaged linter (ruff/flake8) | **not installed** on this machine; no substitute was fabricated |
| Test collection | 480 tests collected from `tests/` and `integrations/resume_harness/tests/` |

## Real database

```
PRAGMA integrity_check            -> ok
schema_migrations                 -> 1, 2, 3, 4, 5
applications                      -> 2 (RESUME_REQUESTED, SHORTLISTED)
jobs                              -> 9
job_source rows                   -> 6
scheduler_state.enabled           -> 0
```

Backups:

- Before any change:
  `~/careerpilot-data/backups/careerpilot-backup-20261117-235837-pre-v2-core.zip`
  (`verified=True`)
- After the work: created and verified at the end of the run (see the final
  message / `careerpilot backup` output).

No migration was applied: the new features use existing tables and columns
(`resume_handoff.rh_person`, `rh_app_id`, `rh_output_ref` already existed in v5).

## Live (real-world) checks performed

| Check | Result |
| --- | --- |
| Resume Harness CLI probe (`rh.py --version`, help, person list) | reachable, version reported |
| `careerpilot doctor` | all `[OK]`; Gmail `[INFO] not configured` |
| `careerpilot scheduler run --dry-run --limit 2` | 23 scan targets, 0 failures, 0 jobs stored |
| `careerpilot connections` | 23 platforms, 1 connected (harness), 7 live-tested, 0 fabricated |
| Application row statuses after the dry run | unchanged |

Nothing was sent, submitted or connected. Gmail, WhatsApp and the portal
accounts remain unconnected because no credentials exist here.

## Coverage against the required test list

| # | Requirement | Where |
| --- | --- | --- |
| 1–10 | VAPT, pentest, web, API, network, network-security, AI security, AI red team, SOC L1, cyber analyst discovery | `test_pipeline_e2e.py` A–F, `test_matching.py`, `test_roles.py` |
| 11 | LinkedIn hiring announcement import | `test_hiring_posts.py`, `test_pipeline_e2e.py` G |
| 12 | LinkedIn job-alert import | `test_gmail_alerts.py`, `test_alert_parse.py`, `test_pipeline_e2e.py` S |
| 13 | Naukri job-alert import | `test_alert_parse.py`, `test_pipeline_e2e.py` S |
| 14 | Indeed job-alert import | `test_alert_parse.py` |
| 15 | Other platform alerts | `test_alert_parse.py` (Hirist/TimesJobs/Freshersworld patterns) |
| 16 | Application-email extraction | `test_email_routes.py`, pipeline H |
| 17 | Email destination verification | `test_email_routes.py`, pipeline I |
| 18 | Job matching | `test_matching.py`, pipeline C–F |
| 19 | Company research | `test_companies.py` (in `test_web_features.py` coverage) |
| 20 | Resume Harness profile retrieval | `integrations/resume_harness/tests`, `test_handoff.py` |
| 21 | JD handoff | `test_handoff.py`, pipeline J |
| 22 | Resume generation where supported | `test_resume_generate.py` (fake runner) |
| 23 | PDF/DOCX retrieval | `test_resume_generate.py` (file verification) |
| 24 | Resume evidence validation | `integrations/resume_harness/tests` |
| 25 | Gmail OAuth status | `test_gmail.py`, `test_gmail_verify.py` |
| 26 | Gmail read-only sync | `test_gmail_alerts.py`, `test_gmail.py` |
| 27 | Gmail send-scope validation | `test_gmail_verify.py` |
| 28 | Draft creation | `test_outreach.py`, pipeline K |
| 29 | Controlled test-email workflow | `test_apply.py`, pipeline L |
| 30 | Duplicate application prevention | `test_apply.py`, pipeline M–N |
| 31 | Application tracker | `test_tracker.py`, pipeline P |
| 32 | Recruiter reply classification | `test_gmail.py`, pipeline O |
| 33 | Daily reporting | `test_pipeline_e2e.py`, `test_scheduler.py` |
| 34 | Dashboard integration statuses | `test_connections.py` (page + API) |
| 35 | WhatsApp connection status | `test_whatsapp.py`, `test_connections.py` |
| 36 | Scheduler dry run | `test_scheduler.py`, pipeline T (stubbed scan) |

## New tests added in this run

| File | Focus |
| --- | --- |
| `tests/test_alert_parse.py` | portal detection, block parsing, company/title disambiguation, HTML bodies, injection safety |
| `tests/test_connections.py` | status vocabulary, honesty invariants (including withdrawing a live-tested claim after a failed run), summary maths, dashboard page and JSON API |
| `tests/test_resume_generate.py` | prepare, start-menu flags, ambiguity stop, generate, failure paths, file verification, audit |
| `tests/test_gmail_verify.py` | client-file checks, read vs send, account pinning, broken token |
| `tests/test_pipeline_e2e.py` | S–T: portal alert import end-to-end, dedupe, scheduler dry run, matrix consistency |
| `tests/test_gmail_alerts.py` | moved dry-run/cap expectations to `deferred_imports` |

## Honest gaps (not test failures)

1. Gmail has never been connected or live-tested here.
2. WhatsApp has never been connected or live-tested here.
3. `resume generate` was exercised only against a scripted runner; the real
   harness run needs resume text that the harness authors itself.
4. No portal search, ATS submission or LinkedIn/Naukri messaging is tested
   because none is implemented.
5. The scheduler's full (non-dry) cycle has never run; only the dry run.

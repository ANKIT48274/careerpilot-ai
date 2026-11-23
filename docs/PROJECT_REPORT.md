# CareerPilot AI — project report

Snapshot: **2026-11-23**. Local, single-user, Python 3.14. Numbers below come
from the live database and a full test run on that date.

## 1. What this is

CareerPilot AI is a local career platform for autonomous job discovery,
explainable matching, application tracking, public-form application filling, and
a controlled handoff to a separate resume harness. It runs on one machine, keeps
all candidate data outside the source tree, and never submits anything without
an explicit gate.

It is not a scraper farm and not a captcha solver. Every route it uses is a
public endpoint or a public application form, and every place it cannot
legitimately proceed is reported back to the candidate as a manual link.

## 2. The daily pipeline

A systemd user timer ticks hourly. The run starts on the first tick after
`last_success + 24h`, so a machine that was off at a fixed hour still catches up
on the next boot. One run executes, in order:

| Stage | What happens |
| --- | --- |
| Scan | 10 configured sources and 38 source instances: Greenhouse, Lever, Ashby, Workable, official careers pages (HTML / JSON-LD), RSS/Atom alert feeds, Gmail job alerts, Naukri/LinkedIn/Indeed alert mail, manual imports |
| Alerts | Parses portal alert mail for postings that have no candidate API |
| Analyse | Deterministic requirement extraction and transparent weighted scoring |
| Email routes | Extracts a published application address only when the posting asks for applications by email |
| Email auto-apply | Rule-based queue: one email per eligible job, resume attached, every strict gate checked |
| ATS apply | Fills and submits public Greenhouse / Lever / Ashby / Workable forms |
| Research | Company research for the newest high-value jobs (bounded) |
| Recruiters | Public recruiter lookup for the top matches (bounded) |
| Digest | Writes `reports/daily-<date>.md` from database facts only |
| WhatsApp | Sends the same digest, plain text, to the candidate's own number |

Manual `careerpilot scheduler run` always runs immediately. The timer passes
`--respect-interval`, so the hourly ticks stay quiet until the day is up.

## 3. What stays manual, and why

| Situation | Behaviour |
| --- | --- |
| Naukri / LinkedIn Easy Apply / Indeed / Workday | Login-based portals. Automated submission is not attempted: account bans and terms-of-service risk. The digest carries the direct link. |
| Cloudflare Turnstile (mostly Workable) | The widget renders only after a submit click. The honest path is `apply ats --handoff SECONDS`: the form is filled, submit is clicked, the window stays open, the candidate ticks the box, and the confirmation is recorded. No token injection, no solver. |
| SmartRecruiters Easy Apply | Answers an automated browser with a "slide right to secure your access" wall, so it is detected but left out of the driven providers and reported as a manual link. |
| Unknown required question | The attempt stops and the unanswered question is reported. Nothing is invented. |
| Employer confirmation missing | Status stays `filled`/`blocked`, never `APPLIED`. |

## 4. Safety gates

- Truth gate: no number, date, client, tool, title or experience is invented. A
  missing fact stops the attempt and is reported.
- Two-step sending: email requires `apply run --confirm SEND`, ATS requires
  `apply ats --confirm SEND`. The scheduler may send only when
  `scheduler.auto_apply` is on **and** an enabled `rule_based` policy exists
  **and** every per-job gate passes.
- Per-job gates: match score floor (55, focus roles 45), role family allowlist,
  published-email requirement, duplicate protection, 12-hour retry cooldown,
  daily limits, contact completeness, resume library.
- Captcha: never bypassed, never farmed, never solved by the bot.
- Data separation: the database, secrets, browser profile, audit screenshots and
  generated documents live in a separate data directory. Contact values are
  never printed and never committed.
- Forward-only application lifecycle; `APPLIED` requires employer confirmation
  recorded as evidence.

## 5. Architecture

```
careerpilot/
  connectors/      source connectors (greenhouse, lever, ashby, workable, ...)
  scan.py          discovery, dedupe, alert ingestion
  matching.py      scoring and breakdown
  email_routes.py  published application address extraction
  apply.py         policy, gates, email queue, resume library
  ats.py           ATS queue, gates, attempts, audit trail
  ats_browser.py   provider adapters, generic filler, handoff, honest block reports
  scheduler.py     locked daily run, systemd units, hourly availability mode
  reports.py       daily digest from database facts
  whatsapp_web.py  plain-text digest delivery to the candidate's own number
  web/             FastAPI dashboard
```

The dashboard, CLI and scheduler share the same service functions; nothing
duplicates business rules.

## 6. Verification on 2026-11-23

- `pytest`: **758 passed**, 36 warnings, 60s.
- `careerpilot config-check`: valid.
- Full pipeline run: 38 sources, 0 failures, 332s, `last_error = null`.
- Digest: 99 new jobs (day total), 173 active, 11 high-match, 6 submitted.
- WhatsApp: digest delivered, 10 parts, 21,784 characters, text only.
- ATS: 31 attempts for the day — 2 submitted (Greenhouse), 9 filled, 17 blocked
  with a reason, 2 failed, 1 closed. Cooldown, family and duplicate gates
  explain the rest.
- Focus roles (Junior Penetration Tester, VAPT, AI Security): 33 active, 6
  applied, 1 ready for a manual Easy Apply, 26 pending — of those, 23 sit on
  login-only portals or postings without a published address, which is exactly
  the manual class described in section 3.

## 7. Known limits

- Public-form coverage is what it is: Greenhouse, Lever, Ashby and Workable.
  Other detected families stay manual until a run proves they work.
- Workable needs a human tick on Turnstile; the handoff mode records the result
  only after the page confirms.
- Alert mail quality decides coverage for portals without a candidate API.
- The WhatsApp Web sender is an unofficial browser automation. It is text-only,
  self-addressed, and the supported path remains Meta's Cloud API.

## 8. Quick start

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # dashboard login, session secret
python3 scripts/careerpilot init
python3 scripts/careerpilot doctor
python3 scripts/careerpilot scan
python3 scripts/careerpilot scheduler run --dry-run
```

Enabling automation is deliberate:

```bash
python3 scripts/careerpilot scheduler install
python3 scripts/careerpilot scheduler enable --confirm "ENABLE SCHEDULER"
```

## 9. Snapshot numbers

| Metric | Value |
| --- | --- |
| Sources / source instances | 10 / 38 |
| Jobs tracked | 174 |
| Matches scored | 249 |
| Applications | 8 (6 submitted on the snapshot day) |
| ATS attempts | 31 (2 submitted, 9 filled, 17 honestly blocked) |
| Tests | 758 passed |
| Candidates contacted automatically | 0 without a strict gate |

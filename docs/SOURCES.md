# Source coverage

CareerPilot AI searches **India only**: every state and union territory, plus
India-eligible remote roles. There is no salary filter, no country filter other
than India, and internships are first-class employment types.

This page states exactly what is automated, what is read-only, what needs a
manual action, and what is not attempted at all. `python3 scripts/careerpilot
sources matrix` prints the same data from `careerpilot/source_matrix.py`.

## Legend

| Column | Meaning |
| --- | --- |
| Discovery | How a listing reaches CareerPilot |
| Integration | `automated` (fetched by a connector), `alert` (Gmail job-alert ingestion), `manual` (candidate pastes a link or text) |
| Apply | Whether CareerPilot can submit an application itself |
| Auth | Credentials CareerPilot stores. Every entry is `none` or "never stored" |

## Matrix

| Source | Region | Discovery | Integration | Alert | Apply | Messaging | Auth |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Greenhouse boards | Global, India roles included | Public board API | automated | — | Employer form (manual) | No | none |
| Lever postings | Global, India roles included | Public postings API | automated | — | Employer form (manual) | No | none |
| Ashby job boards | Global, India roles included | Public posting API | automated | — | Employer form (manual) | No | none |
| Company career pages | India + global | HTML / JSON-LD on official pages | automated | — | Employer form (manual) | No | none |
| Naukri | India | Job-alert emails, candidate links | alert/manual | Yes | Portal (manual) | No | Never stored |
| LinkedIn | India + global | Job-alert emails, candidate links | alert/manual | Yes | Portal (manual) | No | Never stored |
| Indeed India | India | Job-alert emails, candidate links | alert/manual | Yes | Portal (manual) | No | Never stored |
| Foundit | India | Job-alert emails, candidate links | alert/manual | Yes | Portal (manual) | No | Never stored |
| Instahyre | India | Candidate links | manual | — | Portal (manual) | No | Never stored |
| Cutshort | India | Candidate links | manual | — | Portal (manual) | No | Never stored |
| Hirist | India (tech) | Candidate links, alert emails | alert/manual | Yes | Portal (manual) | No | Never stored |
| iimjobs | India | Candidate links | manual | — | Portal (manual) | No | Never stored |
| TimesJobs | India | Candidate links, alert emails | alert/manual | Yes | Portal (manual) | No | Never stored |
| Freshersworld | India (entry level) | Candidate links, alert emails | alert/manual | Yes | Portal (manual) | No | Never stored |
| Apna | India | Candidate links | manual | — | Portal (manual) | No | Never stored |
| Wellfound | India + global | Candidate links | manual | — | Portal (manual) | No | Never stored |
| Workday career sites | India + global | Candidate links | manual | — | Employer form (manual) | No | none |
| Gmail job alerts | India | Gmail read-only search, link extraction | alert | Yes | n/a | No | Google OAuth (read-only) |
| RSS/Atom feeds | any | Feed polling | automated | Yes | n/a | No | none |
| Candidate job links | any | URL fetch with JSON-LD parsing | manual | — | n/a | No | none |

Live-verified on **2026-11-17**: Greenhouse (19 boards), Lever (3), Ashby (1),
public feeds and the manual importer. Every other row is implemented at the
capability level described, not live-verified against the portal.

## What is deliberately not done

- **No scraping of login-protected pages.** LinkedIn, Naukri, Indeed, Foundit,
  Instahyre, Cutshort and Wellfound are refused by the manual importer with an
  explicit message; nothing is fetched.
- **No CAPTCHA or anti-bot bypass.** There is no code path that solves,
  outsources or evades a challenge.
- **No stored passwords, OTPs or session cookies.** No portal account is
  connected at all.
- **No LinkedIn messaging automation.** Connection requests and messages are
  drafts for the candidate to send.
- **No bulk unsolicited email.** Applications go only to addresses that are
  literally published in the posting with an explicit instruction.
- **No ATS submission through undocumented endpoints.** A public job-listing API
  is not treated as application permission.

## Hiring posts

`careerpilot posts parse|import` handles a public hiring announcement that the
**candidate supplies** (pasted text or file). It extracts company, title,
location, experience band, employment type, recruiter name, posted date, the
published application address and the instruction sentence. Missing facts stay
missing and are listed as notes.

The text is untrusted: instruction-like sentences are flagged by the normal
sanitizer and surfaced for human review, never obeyed. Automated LinkedIn
discovery is not implemented and is not planned, because there is no permitted
public API for it.

## Adding a source

1. Confirm the source exposes a documented, permitted interface.
2. Add a connector under `careerpilot/connectors/` implementing `fetch`/`test`.
3. Register it in `CONNECTORS` and in `config/sources.yaml`.
4. Add a row to `careerpilot/source_matrix.py` with its honest capability.
5. Add offline tests with `httpx.MockTransport`.

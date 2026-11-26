# Applications (email and public ATS forms)

CareerPilot prepares and, when every gate passes, submits an application through
one of two routes:

1. **Email** — an address literally published in the posting, sent through the
   candidate's own Gmail account.
2. **Public ATS form** — the Greenhouse, Lever or Ashby form the employer
   publishes for direct applications, filled and submitted in a real browser.

Nothing goes through a private ATS API, and no portal account (Naukri, LinkedIn,
Indeed, Workday) is connected.

## The three modes

| Mode | Value | Behaviour |
| --- | --- | --- |
| 1 | `draft_only` | Drafts are prepared and exported. Sending is refused. |
| 2 | `approval_required` (default) | Each application needs an approved draft **and** an approved application, then an explicit `send`. |
| 3 | `rule_based` | After explicit activation, one queue run can prepare and send eligible applications within the approved limits. There is no timer. |

```bash
careerpilot apply policy show
careerpilot apply policy set --mode draft_only
careerpilot apply policy set --mode approval_required --min-score 55 --daily-limit 5
```

Mode 3 activation requires all of the following, in one command:

```bash
careerpilot apply policy set \
  --mode rule_based --enable \
  --family offsec --family web_api \
  --min-score 55 --daily-limit 5 \
  --signature-name "Ankit Patidar" \
  --confirm "ENABLE AUTO APPLY"
```

Missing any of these is an error, not a warning:

- the exact phrase `ENABLE AUTO APPLY`
- at least one allowed role family
- `--enable`
- a signature name (the public name only — contact details stay out of CareerPilot)
- a score floor and a daily limit inside 0–100

### Rule-based sends have extra hard gates

A queue run evaluates every candidate in *strict* mode. These checks exist only
for automatic sends and are never relaxed by policy:

| Gate | What it requires |
| --- | --- |
| `job_active` | status is not closed/expired/removed/archived/filled, and `last_verified_at` is within 30 days |
| `full_jd` | the stored description is a real posting: no `partial listing` / `Alert excerpt` marker, at least 600 characters, not truncated, and at least 2 extracted requirements |
| `match_score` | stored score at or above `min_score` (JD-derived, not title-only) |
| `role_family` / `family_allowed` | title classifies into an approved cyber family |
| `published_email` / `recipient_affiliation` / `recipient_confidence` | an address literally published for applications, on the employer domain, medium/high confidence |
| `duplicate_application` / `recipient_history` | no prior submission and no recent contact |
| resume | `resume_ref` is an absolute PDF path that exists, is non-empty, under 8 MiB, and starts with `%PDF-` |

The resume must belong to **this** posting. Resolution order:

1. `application.resume_ref` — written when `careerpilot resume generate` exports
   the harness output for this application.
2. `apply.resume_jobs_dir` / `<job_id>.pdf` — a resume built for this job and
   exported under the job id.
3. The role-family library (`apply.resume_library`) — only when
   `apply.tailored_resume_required` is `false`.

With `apply.tailored_resume_required: true` (the default) an application with no
resume of its own is blocked, not sent with a generic file. The reason names the
two commands that build one (`careerpilot resume prepare`, then
`careerpilot resume generate`). The chosen path is written back to the
application, so the audit trail names the exact file that was attached.

The resume is attached as a real PDF attachment. If the library has no match and
`resume_ref` is empty, the application stays in the manual review queue and
nothing is sent. Gmail API is the only provider that can carry the attachment.

A post imported with `linkedin import-post --confirm IMPORT` is candidate-supplied
and confirmed, so it is treated as a complete description (it is not an alert
excerpt). It still needs the published email, an approved family and the score
floor.

If a job came from an alert email, the stored text is a stub and will never pass
`full_jd`. Replace it with the real posting before expecting anything to send:

```bash
careerpilot jobs update JOB_ID --file full-posting.json   # {"description": "..."}
careerpilot jobs analyze --job-id JOB_ID                  # re-extract and re-score
```

Inspect the same gates without sending anything:

```bash
careerpilot apply check JOB_ID --strict
careerpilot apply run --dry-run          # reports every candidate and its blockers
```

`--dry-run` never prepares, approves or sends, and writes no records.

## The application pipeline

1. **Discover** the job (connector, alert email or candidate link).
2. **Extract the published address** (`email-routes`). An address becomes a
   route only when the posting explicitly says to send an application, resume or
   CV to it. Support, sales, billing, privacy and `no-reply` addresses are
   classified as non-application contacts and never used.
3. **Analyse** the posting and score it against the verified profile
   (`jobs analyze`). A missing score blocks the pipeline rather than defaulting.
4. **Evaluate** eligibility (`apply check JOB_ID`). Every check is printed with
   its reason.
5. **Prepare** (`apply prepare JOB_ID`): create the application, move it to
   `APPLICATION_READY`, draft the email to the published address, fill only the
   public signature name, and delete the `{{CONTACT}}` placeholder rather than
   guessing contact details.
6. **Approve** the draft (`outreach approve DRAFT_ID --confirm APPROVE`) and the
   application (`apply approve APP_ID --confirm APPROVE`).
7. **Send** (`apply send APP_ID --confirm SEND`). The provider is `gmail_api`
   (or `smtp`). Sending requires `CAREERPILOT_GMAIL_SEND_ENABLED=true`, an
   approved draft with no placeholders, a verified route that still matches the
   recorded address, and a connected account.
8. **Record** the Gmail message id, the submission timestamp, the confirmation
   evidence and the resume reference.
9. **Track** replies (`gmail sync`) — only threads CareerPilot sent into are
   inspected, and only metadata plus a ≤500-character snippet is stored.

### Eligibility checks

| Check | Blocks when |
| --- | --- |
| `role_family` | The title does not match an approved role family |
| `family_allowed` | Mode 3 is restricted to families and this one is not listed |
| `match_score` | There is no stored match, or the score is below the floor |
| `injection_flags` | The posting contains instruction-like text |
| `duplicate_application` | An application for this job already exists or was sent |
| `published_email` | No address in the posting has an explicit apply-by-email instruction |
| `recipient_history` | The same address was already emailed inside the lookback window |

## Duplicate and rate protection

- One application per job (`application.job_id` is unique).
- `apply send` refuses an application that already has an `applied_on` value.
- `recipient_history` blocks repeating the same recipient inside
  `contact_lookback_days` (default 30).
- Mode 3 counts today's `communication_log` outbound email rows against
  `daily_limit` before every send.
- A queue run is bounded to 50 candidates per invocation.
- ATS submissions use the same one-application-per-job row, plus their own
  `ats.daily_limit` and a per-job `ats.cooldown_hours` window.

## Safety rules

- Application emails go **only** to addresses published in the posting or the
  official company source. Nothing is guessed, inferred or pattern-built.
- No bulk or unsolicited mail: every recipient is an individual published
  recruitment destination tied to one job.
- Stop and ask a human when: the recipient is uncertain, the address is not
  explicitly published, an eligibility answer is missing, a legal declaration is
  required, a document is missing, payment or sensitive data is requested, a
  duplicate exists, or the source looks suspicious.
- The candidate's contact details live in one private file
  (`<data_dir>/secrets/contact.json`, mode `0600`); they are never printed, never
  committed and never sent to a third party. Passwords, OTPs and session cookies
  are never stored.
- Job postings are untrusted data; instructions inside them are flagged, never
  followed.

## ATS auto-apply

Greenhouse (`job-boards.greenhouse.io`, `boards.greenhouse.io`), Lever
(`jobs.lever.co`), Ashby (`jobs.ashbyhq.com`), Workable (`jobs.workable.com`,
`apply.workable.com`) and SmartRecruiters (`jobs.smartrecruiters.com`, public
Easy Apply) publish the application form itself. `careerpilot apply ats` fills
those forms with the candidate's own details and, when asked, submits them.

Thirteen ATS families are detected (`PROVIDER_HOSTS` in
`careerpilot/ats_browser.py`): the five above plus Recruitee, Breezy,
Teamtailor, BambooHR, Personio, Pinpoint, Zoho Recruit and Keka. Detection and
driving are separate: a family is only driven end to end once it is listed in
`apply.ats.providers`, so an unverified board stays a manual link.

SmartRecruiters stays out of the defaults: its public Easy Apply page answers an
automated browser with a "slide right to secure your access" wall (or a
degraded "an error occurred" page), so it is reported as a manual link instead
of burning an attempt.

### Human-in-the-loop run (`--handoff`)

Boards like Workable only render the Cloudflare Turnstile checkbox after the
submit click. `careerpilot apply ats --handoff 120` fills the form, clicks
submit, leaves a visible Chrome window open and waits: the candidate ticks the
box, the page confirms, and the run records `APPLIED` with the confirmation
text. Nothing is ticked, solved or tricked by the bot.

`apply.ats.profile_dir` keeps one real Chrome profile under the data directory
instead of a throwaway browser. That is not a captcha bypass — a profile with
ordinary history and cookies simply looks like the person it belongs to, so
boards escalate to a visible challenge far less often. Set it to `off` to go
back to a clean browser each run.

| Gate | What it requires |
| --- | --- |
| `form_provider` | the URL is one of the supported public form hosts |
| `job_active` | the posting is not closed; a page that says "no longer open" closes the job |
| `role_family` / `family_allowed` | the title classifies into an approved cyber family |
| `duplicate_application` | no prior submission for this job |
| `match_score` | focus roles need `focus_min_score`, others `min_score` |
| `resume` | the reviewed resume for that role family exists on disk |
| `contact` | the private contact file has at least a name and an email |
| `daily_limit` / `cooldown` | bounded attempts per day and one attempt per job per 12h |

What it does with the form:

1. opens the form behind an "Apply now" button, dismisses cookie/consent walls
   by exact button name (a substring match on `ok` would open "Cookies
   settings"), and resolves a real label for every control — the label element,
   `aria-labelledby`, or the nearest wrapper that holds that control and nothing
   else, so one field never inherits its neighbour's question;
2. fills first/last name, email, country, phone, city/state/postcode, the resume
   and the LinkedIn/GitHub/portfolio links, and matches `<select>` options by
   text;
3. handles radio and checkbox groups: the question comes from the heading above
   the options, equal-opportunity questions pick "decline to answer", and
   consent/privacy boxes are ticked only where the text says so;
4. answers recurring questions only from `apply.answers` (`current_ctc`,
   `expected_ctc`, `years_experience`, ...); an unknown **required** question
   stops the job and is reported back instead of being guessed. An address
   field falls back to city/state/country — a street line is never invented;
5. clicks submit, then handles the employer's emailed security code by reading
   that one message from the connected Gmail inbox and typing the code back;
6. records `APPLIED` only after the employer's confirmation page, with a
   screenshot and the confirmation text as evidence.

A CAPTCHA challenge is never solved, farmed or bypassed: the attempt is marked
blocked and the job is listed in the daily message so the candidate can finish
it by hand. Workable puts a Cloudflare Turnstile checkbox in front of submit
(zero height until the click, then a rendered widget), so a Workable form is
filled and verified but never submitted — the attempt reports "human
verification must be ticked by hand" instead of failing silently. `apply.ats.submit: false` fills the form and stops without clicking
submit.

### What is not automated

- **Portals that need an account.** Naukri, LinkedIn Easy Apply, Indeed and
  Workday accounts require a signed-in session; automating them risks the
  candidate's account, so those postings stay manual links (and the digest lists
  them first when they are focus roles).
- **CAPTCHA.** A challenge always stops the job.
- **Portal messaging.** Naukri's Apply/Easy Apply package is prepared by
  `careerpilot naukri prepare` and submitted by the candidate.
- **LinkedIn write actions.** The authorized Composio toolkit also exposes post,
  comment, delete and media-upload tools. CareerPilot records them as `BLOCKED`
  and never calls them; the agent is instructed to use read tools only.
- **Resume generation.** That belongs to Resume Harness (see
  `docs/RESUME_HARNESS_INTEGRATION.md`).

## Commands

```bash
careerpilot apply policy show
careerpilot apply check JOB_ID
careerpilot apply prepare JOB_ID
careerpilot apply approve APP_ID --confirm APPROVE
careerpilot apply send APP_ID --confirm SEND
careerpilot apply run --confirm SEND          # mode 3 only
careerpilot apply ats --dry-run               # which forms would be filled
careerpilot apply ats --job JOB_ID --no-submit
careerpilot apply ats --job JOB_ID --submit --confirm SEND
careerpilot apply ats --submit --confirm SEND # the whole eligible queue
careerpilot apply ats-record JOB_ID --provider greenhouse --confirmation "Track your application"
careerpilot contact init                      # build the private contact file
careerpilot contact show                      # field names only, never values
careerpilot email-routes scan --all
careerpilot naukri prepare JOB_ID             # portal Apply/Easy Apply package
careerpilot gmail naukri-status               # evidence-based portal status updates
careerpilot linkedin status                   # Composio, OAuth and capability states
careerpilot linkedin import-post --file POST.txt --confirm IMPORT
careerpilot linkedin import-job --url URL --title TITLE --company COMPANY
careerpilot email-routes show JOB_ID
```


### What the queue does for each eligible job

1. `prepare` creates the application and a signed email draft.
2. the queue approves that draft on behalf of the active rule-based policy;
3. the application moves to `USER_APPROVED`;
4. `send` re-checks every gate, attaches the resume, sends through Gmail API and
   records the message id, timestamp and attachment name.

Step 2 is what makes a fully automatic send possible; an unapproved draft is
refused by `send`, so a queue that skipped it sent nothing.


### One posting, one command

When you paste a hiring post, the import can carry the application through in
the same command:

```bash
careerpilot linkedin import-post --file post.txt --confirm IMPORT --apply
```

`--apply` analyses the new job, evaluates the strict gates and, only if every
one passes, prepares, approves and sends the email with the library resume. When
a gate blocks it, the command says which one and sends nothing.

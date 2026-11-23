# Required user actions

Everything in the code that can be finished without your accounts is finished.
This is the single, ordered list of what only you can do.

Nothing here asks you to paste a password, OTP, token, OAuth secret or browser
cookie into chat. All secrets go into protected local files.

---

## 0. Nothing is required for these (already working)

```bash
careerpilot doctor
careerpilot connections
careerpilot jobs scan --limit 20          # Greenhouse / Lever / Ashby / career pages / feeds
careerpilot jobs list
careerpilot applications list
careerpilot scheduler run --dry-run       # already executed, 23 sources, 0 failures
```

Discovery, matching, job analysis, company research, application preparation,
tracking, interview prep, skill gaps, reports and the dashboard all run today.

---

## 1. Gmail — connected and verified (sending authorised, nothing sent)

Done on 2026-11-18: OAuth client stored privately, account connected, both
scopes granted, read path live-tested with a dry-run alert search, and
`CAREERPILOT_GMAIL_SEND_ENABLED=true` set. Application policy was switched to
`rule_based` on the candidate's explicit authorization; strict gates still apply
and no email has been sent.

Steps kept for a future re-connect:

1. Open https://console.cloud.google.com/ and pick your project
   (`careerpilot-ai-515016` if you still use it).
2. Enable the Gmail API:
   https://console.cloud.google.com/apis/library/gmail.googleapis.com
3. Configure the OAuth consent screen (External, add your Google account as a
   test user): https://console.cloud.google.com/apis/credentials/consent
4. Create credentials → OAuth client ID → **Desktop app** → download JSON:
   https://console.cloud.google.com/apis/credentials
5. Store it privately:

   ```bash
   mkdir -p ~/careerpilot-data/secrets
   mv ~/Downloads/client_secret_*.json ~/careerpilot-data/secrets/gmail-desktop-client.json
   chmod 600 ~/careerpilot-data/secrets/gmail-desktop-client.json
   ```

6. Add to `~/careerpilot-ai/.env`:

   ```
   CAREERPILOT_GMAIL_CLIENT_FILE=/home/ankit/careerpilot-data/secrets/gmail-desktop-client.json
   CAREERPILOT_GMAIL_ACCOUNT=your.address@gmail.com
   ```

7. Authorize (opens a browser, waits on a loopback port):

   ```bash
   careerpilot gmail connect
   ```

8. **Verify:**

   ```bash
   careerpilot gmail status          # Connected: yes
   careerpilot gmail verify          # Read: yes, Send capability: yes
   careerpilot gmail alerts --dry-run
   ```

9. The send flag is on. Sending still needs an approved draft and an explicit
   provider selection (`careerpilot outreach send <draft> --provider gmail_api --confirm SEND`).
   **Live send test: done on 2026-11-23.** One plain test message was delivered
   through the same Gmail path to the test address the candidate supplied
   (Gmail message id `1a2070b15a1c81b6`). No application was submitted and no
   draft was consumed by the test.

**Limitation to know:** while the consent screen is in *Testing*, Google expires
refresh tokens after 7 days. Re-run `careerpilot gmail connect` when
`gmail verify` reports an invalid token, or publish the app (requires Google
verification). See `docs/GMAIL_SETUP_AND_VERIFICATION.md`.

---

## 2. Job alerts — Naukri, LinkedIn, Indeed, Foundit, Hirist, TimesJobs, Freshersworld

**Why:** these portals have no candidate job API; alert email is the supported
path.

1. On each portal you care about, create job alerts for your target roles and
   locations, delivered to the Gmail address from step 1.
2. Wait for one alert email to arrive.
3. Import:

   ```bash
   careerpilot gmail alerts --dry-run
   careerpilot gmail alerts
   careerpilot jobs list --source naukri
   ```

**Verify:** `careerpilot connections` shows Gmail connected and the portal rows
report imported job counts.

### Naukri account functions (no login or password stored)

Naukri has no candidate API or documented export endpoint. These commands work
only with pages you open yourself and files you save yourself:

```bash
careerpilot naukri status                     # what is supported, what is stored
careerpilot naukri open account               # opens naukri.com in your browser
# save your profile / applied-jobs page yourself, then:
careerpilot naukri import-profile --file ~/Downloads/naukri-profile.json --confirm IMPORT
careerpilot naukri import-applications --file ~/Downloads/applied.csv --confirm IMPORT
careerpilot naukri jd --job-id JOB_ID --file ~/Downloads/job-description.txt --confirm IMPORT
careerpilot gmail naukri-status --dry-run     # see what status mail would change
careerpilot gmail naukri-status
careerpilot naukri prepare JOB_ID             # Apply/Easy Apply package; you submit
```

`naukri prepare` prints the official URL and keeps the tailored resume and
truthful answers with the application. CareerPilot never submits the form; after
you submit, record it with
`careerpilot naukri record APPLICATION_ID --status APPLIED --evidence "what Naukri showed you"`.

Instahyre, Cutshort, iimjobs, Apna and Wellfound have no alert feed here: paste
a posting URL into the dashboard or run
`careerpilot jobs import --url "<posting url>"`.

---

## 3. LinkedIn — Composio MCP, read-only and agent-assisted

**Already done:** the `composio` remote MCP server is configured globally in
`~/.config/opencode/opencode.json` and authenticated in OpenCode
(`opencode mcp list` shows `✓ composio connected`). LinkedIn OAuth was approved
on 2026-11-18, the account was verified with `LINKEDIN_WHO_AM_I`, and the profile
was read with `LINKEDIN_GET_MY_INFO`.

**Python backend — done (2026-11-18):** connected with the workspace consumer
key from **Settings → Sessions & API Key**, saved at
`~/.config/careerpilot/composio_api_key` (`0600`). The workspace key (`ck_...`)
speaks the MCP endpoint; a project key (`ak_...`) would use the REST API. Both
paths are read-only and allow-listed. Verify any time with:

```bash
careerpilot linkedin backend-status
careerpilot linkedin backend-connect   # re-verify with LINKEDIN_WHO_AM_I
careerpilot linkedin backend-test      # one real profile read
```

The key is never stored in the database or printed. Do not put it in
`opencode.json`.

```bash
careerpilot linkedin status
```

**Still blocked, and why:**

| Row | State | What unblocks it |
| --- | --- | --- |
| Post retrieval | BLOCKED | `LINKEDIN_GET_POST_CONTENT` returns `403 Forbidden`; LinkedIn limits member-post reads to approved partners. Nothing you can grant in Composio fixes this today |
| Job discovery / Job details | BLOCKED | The separate `job_search` instant account is out of credits. Add credits at `https://dashboard.composio.dev/~/org/connect/team/budget?add-funds=true` (~$0.0002 per call) or connect your own RapidAPI account |
| Recruiter messaging | NOT_AVAILABLE | No messaging tool exists; sending is never automated |
| Application submission | NOT_AVAILABLE | No application tool exists; you submit on LinkedIn |

**What is genuinely available:** identity and member/company profile reads,
reactions, media metadata and Marketing API lookups. **What is not:** job
search, job details, messaging and application submission. The LinkedIn toolkit
has no such tools, so nothing is invented.

### Daily LinkedIn coverage that is allowed (2026-11-23)

LinkedIn is not scraped and never will be from this project. The supported daily
path is LinkedIn's own job-alert email:

- Three alerts were created in the signed-in session, all daily: `Cyber
  Security` (India), `Penetration Tester` (India) and `VAPT` (India).
- LinkedIn mails those alerts to the connected Gmail account, and the daily
  scheduler run now ingests them automatically (`alerts` step), analyses the new
  postings and feeds them to the email-route scan and the rule-based queue.

Manage them here: https://www.linkedin.com/jobs/jam/

**Why hiring posts are not auto-watched:** LinkedIn's User Agreement forbids
automated reading of the feed and posts, and a logged-in bot that browses posts
or applies on members' behalf gets accounts restricted. CareerPilot therefore
imports a hiring post only when its text is supplied by the candidate
(`careerpilot linkedin import-post --file post.txt --confirm IMPORT`). An agent
can do that sweep in the browser on request, but it is not wired into the timer.

Use LinkedIn for job discovery through alert email and links you supply:

```bash
careerpilot gmail alerts
careerpilot linkedin import-post --file post.txt --confirm IMPORT
careerpilot linkedin import-job --url "<job URL>" --title "<title>" \
  --company "<company>" --description-file jd.txt
careerpilot email-routes show <job-id>
```

**Hiring posts imported on 2026-11-23:** three fresher/intern posts that publish
an application address were read in the browser and imported with
`linkedin import-post` — InfoHash (VAPT Intern, remote), Hackizen Assessments
(VAPT Intern, Delhi NCR only) and PenHexx Security (Security Intern). InfoHash
publishes `support@`, which is deliberately classified as a non-application
mailbox, so it never becomes an auto-apply route. Hackizen publishes a personal
address on the employer domain and is recorded, but the posting restricts
eligibility to Delhi NCR residents, so it is not a sensible auto-apply target
from Indore.

An address is only used when the post explicitly asks for applications at that
address. CareerPilot never guesses one, never fetches LinkedIn, never posts,
comments, messages or applies. Details: `docs/LINKEDIN_COMPOSIO.md`.

---

## 4. Resume Harness — one-time prepare, one authoring step

**Why:** CareerPilot prepares the job/application inside the harness, but the
harness (or its agent workflow) must author the resume text.

1. Shortlist a job and create the application:

   ```bash
   careerpilot applications create <job-id>
   ```

2. Prepare the harness records:

   ```bash
   careerpilot resume prepare <application-id>
   ```

   This creates the company, job and application in the harness and saves the
   start-menu answers (india, 1 page, A4, photo off, cover letter off, apply
   routes on, CV off).

3. In `~/resume-harness`, use its normal workflow to author the resume for that
   application (`app save resume-md`). CareerPilot does not write resume text.
4. Generate and validate:

   ```bash
   careerpilot resume generate <application-id>
   ```

**Verify:** the command prints `Status: resume_ready` and the verified PDF path.
If it says `built_needs_review`, read the failing check and fix it in the
harness.

If the harness has a similar-titled job with different text, CareerPilot stops
and asks you which one it is. Answer inside the harness.

---

## 5. WhatsApp — optional

**Why:** the dashboard and email reports already work. WhatsApp needs an
official Meta business setup.

**Prepared on 2026-11-23:** commented placeholders for every WhatsApp key are in
`.env`, so only the values are missing. `careerpilot notify whatsapp status`
still reports `disabled` because no Meta app exists yet — nothing can be
invented or faked.

1. Create a Meta app: https://developers.facebook.com/apps/
2. Add the WhatsApp product, link a business account and a phone number.
3. Create two approved templates (daily digest, single-job alert).
4. Set in `.env`:

   ```
   CAREERPILOT_WHATSAPP_ENABLED=true
   CAREERPILOT_WHATSAPP_PHONE_ID=
   CAREERPILOT_WHATSAPP_TOKEN=
   CAREERPILOT_WHATSAPP_RECIPIENT=91XXXXXXXXXX
   CAREERPILOT_WHATSAPP_TEMPLATE_DIGEST=
   CAREERPILOT_WHATSAPP_TEMPLATE_ALERT=
   CAREERPILOT_WHATSAPP_TEMPLATE_LANG=en
   ```

5. **Verify:** `careerpilot notify whatsapp status` shows `configured: true`.
   Send a single test with `careerpilot notify whatsapp send --kind alert --confirm SEND`.

A personal WhatsApp account cannot act as an API sender. No Web/QR automation
exists in this project. See `docs/WHATSAPP_INTEGRATION.md`.

### Local WhatsApp Web text (unofficial, opt-in)

If you only want a daily text summary on your own number, there is a local
WhatsApp Web path that needs no Meta app:

```bash
python3 scripts/careerpilot notify whatsapp-web login     # scan the QR once
python3 scripts/careerpilot notify whatsapp-web status
python3 scripts/careerpilot notify whatsapp-web send --confirm SEND
```

Number goes in `.env` as `CAREERPILOT_WHATSAPP_WEB_NUMBER` (country code, digits
only). It sends one plain-text summary a day to that number only: new jobs,
strongest matches with scores, what was applied to, dashboard link. Enable the
daily step with `notifications.whatsapp_web: true` in `config/settings.yaml`.

This is browser automation, not the official API: WhatsApp's terms do not cover
it and the session can expire or be restricted. Read `docs/WHATSAPP_WEB.md`
before relying on it.

---

## 6. Scheduler — enable when you are ready

A real dry run already succeeded (23 scan targets, 0 failures, nothing stored).
The systemd user unit and timer are installed but **not active**; activation
still waits for the exact confirmation phrase.

The daily run now also:
- reads portal alert mail (Naukri, LinkedIn, Indeed, Foundit, Hirist, TimesJobs,
  Freshersworld) through the connected Gmail account;
- records published application addresses for every posting that has none yet;
- sends applications (`scheduler.auto_apply: true` in `config/settings.yaml`),
  but only when the apply policy is an enabled `rule_based` policy **and** every
  strict per-job gate passes: live posting, real JD, JD-derived score at or above
  the minimum, a published address on the employer domain, no prior application
  or recent contact, and a tailored resume PDF. Any failure stays in the manual
  queue. Turn it off with:

```bash
# edit config/settings.yaml
scheduler:
  auto_apply: false
```

```bash
careerpilot scheduler status
careerpilot scheduler install
careerpilot scheduler enable --confirm "ENABLE SCHEDULER"
```

**Verify:** `careerpilot scheduler status` shows `enabled: True`, `mode:
when_available` and a `due_at` about 24 hours after the last success. The timer
ticks hourly and runs on the first tick at or after that time, so a laptop that
was off still catches up when it starts. To stop it:
`careerpilot scheduler disable --confirm "DISABLE SCHEDULER"`.

### Dashboard autostart — done (2026-11-23)

`~/.config/systemd/user/careerpilot-dashboard.service` is enabled at login and
keeps the dashboard on `http://127.0.0.1:8765` with `Restart=on-failure`, so it
no longer has to be started by hand.

```bash
systemctl --user status careerpilot-dashboard.service
systemctl --user restart careerpilot-dashboard.service
```

---

## 7. Rule-based application email — enabled on 2026-11-18

Mode is now `rule_based` with `enabled=true`, `min_score=70`, `daily_limit=10`,
`require_published_email=true`, families `offsec, web_api, network_security,
ai_security, general_cyber, soc`, signature `Ankit Patidar`.

That means no individual approval is needed for an application that passes every
strict gate, and the daily scheduler run now sends such applications itself
(`scheduler.auto_apply: true`). The gates are not optional: live and recently
verified posting, a real (non-alert) job description, a JD-derived score, a
published address on the employer domain, no prior application or recent contact,
and a tailored resume PDF that exists and is readable. Anything that fails stays
in the manual review queue.

Inspect current behaviour without sending:

```bash
careerpilot apply policy show
careerpilot apply run --dry-run
careerpilot apply check <job-id> --strict
```

Return to approval mode any time:

```bash
careerpilot apply policy set --mode approval_required --disable
```

---

## 8. Optional expansion — partly done (2026-11-23)

- Company registry: 33 boards, all re-verified live with `careerpilot sources test`
  on 2026-11-23. New boards added: Wiz, Chainguard, Rubrik, Tenable, Abnormal
  Security, BeyondTrust, Bishop Fox, Dragos, Huntress (Greenhouse) and Perplexity
  AI (Ashby).
- Alert feeds: three public feeds registered, reachable and scanned —
  Remotive (cybersecurity), Jobicy (India) and We Work Remotely (DevOps/SysAdmin).
  Manage them with `careerpilot sources feed list|test|scan`.
- Full Naukri JDs: eight live postings imported on 2026-11-23 (Training Basket,
  Spero Healthcare, ProArch, Riyom Technologies, Sveltetech, Precise Testing
  Solution, SecureLayer7, Reward360) so matching and the `full_jd` gate see real
  text. None of them publishes an application email.
- Still optional: more company career pages / ATS boards in
  `config/companies.yaml` (public tokens only), more feeds with
  `careerpilot sources feed add --name "<name>" --url "<feed>"`, and
  `careerpilot jobs add --url "<url>"`.

---

## 9. Security housekeeping

- Keep `~/careerpilot-ai/.env` out of Git (already ignored) and mode `0600`.
- Revoke Gmail access: `careerpilot gmail revoke` (also removes the local token).
- Back up before changes: `careerpilot backup create --label <label>`.
- Rotate the dashboard password and session secret if you ever shared them.

---

## Verification summary

| Check | Command | Success looks like |
| --- | --- | --- |
| Environment | `careerpilot doctor` | all `[OK]`, Gmail `[INFO]` until connected |
| Every platform | `careerpilot connections` | honest states; no false `CONNECTED` |
| Gmail read | `careerpilot gmail verify` | `Read ... yes` |
| Gmail send | `careerpilot gmail verify` | `Send capability: yes` |
| Alerts | `careerpilot gmail alerts --dry-run` | parsed jobs listed, nothing stored |
| Harness | `careerpilot resume status` | available, person resolved |
| Resume | `careerpilot resume generate <app>` | `Status: resume_ready` + PDF path |
| WhatsApp | `careerpilot notify whatsapp status` | `configured: true` |
| Scheduler | `careerpilot scheduler status` | `enabled: True`, `mode: when_available`, `due_at` set |
| Dashboard | `systemctl --user is-active careerpilot-dashboard` | `active` |
| Feeds | `careerpilot sources feed list` | three feeds `[on]`, health ok |

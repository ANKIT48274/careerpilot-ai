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
careerpilot schedule run --dry-run        # already executed once, 0 failures
```

Discovery, matching, job analysis, company research, application preparation,
tracking, interview prep, skill gaps, reports and the dashboard all run today.

---

## 1. Gmail — highest impact

**Why:** unlocks job-alert ingestion, reply sync and application email.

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
   careerpilot gmail verify          # Read: yes
   careerpilot gmail alerts --dry-run
   ```

9. Only when you want sending:

   ```
   CAREERPILOT_GMAIL_SEND_ENABLED=true
   ```

   then `careerpilot gmail verify` must show `Send capability: yes`.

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

Instahyre, Cutshort, iimjobs, Apna and Wellfound have no alert feed here: paste
a posting URL into the dashboard or run
`careerpilot jobs add --url "<posting url>"`.

---

## 3. LinkedIn hiring posts — optional, no setup

When you see a useful hiring post, either copy its URL or the text:

```bash
careerpilot posts parse --text "<paste the post>"
careerpilot posts import --url "<post url>"
careerpilot email-routes show <job-id>
```

An address is only used when the post explicitly asks for applications at that
address. CareerPilot never guesses one.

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

---

## 6. Scheduler — enable when you are ready

A real dry run already succeeded (23 scan targets, 0 failures, nothing stored).

```bash
careerpilot scheduler status
careerpilot scheduler install
careerpilot scheduler enable --confirm "ENABLE SCHEDULER"
```

**Verify:** `careerpilot scheduler status` shows `enabled: True` and a next run
at 08:30 Asia/Kolkata. To stop it: `careerpilot scheduler disable --confirm "DISABLE SCHEDULER"`.

---

## 7. Rule-based application email — only if you want it

The default is `APPROVAL_REQUIRED`; every email needs your approval. Automatic
sending stays off until you type the exact phrase:

```bash
careerpilot apply policy set --mode rule_based_auto_application_email \
  --confirm "ENABLE RULE-BASED APPLICATION EMAIL"
```

Even then, mail is only sent when the posting explicitly publishes an
application address and every gate passes (verified job, verified address,
matching resume, truth check, duplicate check, daily limit). Review the policy
first:

```bash
careerpilot apply policy show
```

Return to approval mode any time:

```bash
careerpilot apply policy set --mode approval_required --confirm "SET APPROVAL REQUIRED"
```

---

## 8. Optional expansion

- Add more company career pages / ATS boards in `config/companies.yaml` (public
  tokens only).
- Add RSS/Atom feeds: `careerpilot sources feed add --name "<name>" --url "<feed>"`.
- Import a job by URL: `careerpilot jobs add --url "<url>"`.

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
| Scheduler | `careerpilot scheduler status` | `enabled: True`, next run 08:30 IST |

# Gmail setup and verification

Checked against the code and Google's documentation on **2026-11-18**.

## Current status

| Fact | Value |
| --- | --- |
| OAuth implementation | complete (installed-app flow, PKCE, dynamic loopback, refresh, revoke) |
| OAuth client JSON | **missing** on this machine |
| Account authorization | **no** |
| Read permission | no |
| Send permission | no |
| Job-alert ingestion | code complete, needs a connected account |
| Reply sync | code complete, needs a connected account |
| Live test | never performed (no account to test) |

Check it yourself:

```bash
careerpilot gmail status
careerpilot gmail verify          # read vs send, sends nothing
```

## What the code does

- `careerpilot/gmail/auth.py` implements the Google installed-application flow
  with PKCE, a loopback redirect on `127.0.0.1`, token refresh, account pinning
  (`CAREERPILOT_GMAIL_ACCOUNT`) and revocation.
- Scopes requested: `gmail.send` and `gmail.readonly`. Nothing else.
- The token is written atomically with mode `0600` to
  `~/careerpilot-data/secrets/gmail_token.json` (outside Git).
- `careerpilot/gmail/alerts.py` searches only a narrow alert query and stores
  message metadata plus the alert excerpt. It does not download the inbox.
- `careerpilot/gmail/replies.py` inspects only threads created by CareerPilot
  application emails.
- `careerpilot/gmail/verify.py` reports read and send capability separately and
  never sends anything.

## One-time setup

1. Open the Google Cloud console: https://console.cloud.google.com/
2. Select or create the project you want to use (the previously reported
   project id was `careerpilot-ai-515016`).
3. **APIs & Services → Library → Gmail API → Enable.**
   https://console.cloud.google.com/apis/library/gmail.googleapis.com
4. **APIs & Services → OAuth consent screen.** Configure it as *External*,
   add your own Google account as a test user, and keep the app in *Testing*
   unless you intend to publish it. Consent-screen policy:
   https://support.google.com/cloud/answer/9110914
5. **APIs & Services → Credentials → Create credentials → OAuth client ID →
   Application type: Desktop app.** Download the JSON.
   Credentials page: https://console.cloud.google.com/apis/credentials
6. Move the JSON somewhere private and point the environment at it:

   ```bash
   mkdir -p ~/careerpilot-data/secrets
   mv ~/Downloads/client_secret_*.json ~/careerpilot-data/secrets/gmail-desktop-client.json
   chmod 600 ~/careerpilot-data/secrets/gmail-desktop-client.json
   ```

   Add to `~/careerpilot-ai/.env` (never commit it):

   ```
   CAREERPILOT_GMAIL_CLIENT_FILE=/home/ankit/careerpilot-data/secrets/gmail-desktop-client.json
   CAREERPILOT_GMAIL_ACCOUNT=your.address@gmail.com
   ```

7. Authorize. This opens a browser and waits on a loopback port:

   ```bash
   careerpilot gmail connect
   ```

8. Verify:

   ```bash
   careerpilot gmail status
   careerpilot gmail verify
   careerpilot gmail alerts --dry-run
   ```

`gmail verify` shows:

```
Read (job alerts, replies): yes|no
Send scope granted: yes|no
Send flag on: yes|no
Send capability: yes|no
```

## Alert ingestion

`careerpilot gmail alerts` reads alert mail only; it never follows a link and
never fetches a portal page. A listing is stored only when the email itself
names the title, the company **and** the location; every other line becomes a
manual action. Each run stores at most five jobs, so a first backfill can use an
explicit larger batch:

```bash
careerpilot gmail alerts --dry-run            # report, write nothing
careerpilot gmail alerts --max-imports 30     # one-off backfill
```

## Sending policy

Sending is off until **both** conditions hold:

1. `gmail.send` was granted at consent time; and
2. `CAREERPILOT_GMAIL_SEND_ENABLED=true` is set.

Even then, the workflow default is `APPROVAL_REQUIRED`. Automatic sending also
requires the exact phrase `ENABLE RULE-BASED APPLICATION EMAIL`. Only
applications whose posting explicitly publishes an application address can ever
be sent automatically.

## Testing mode limitation (important)

While the OAuth consent screen is in **Testing** and the app is unverified,
Google expires refresh tokens after **7 days**. A long-lived connection needs
either re-consent every week or publishing the app (which requires Google
verification for the Gmail scopes). Google's OAuth policy:
https://developers.google.com/identity/protocols/oauth2

Recommended for a single-user local tool: keep the app in Testing, and re-run
`careerpilot gmail connect` when `gmail verify` reports an invalid refresh token.
Do not publish an unverified app.

## What is never done

- No password, OTP or app password is requested or stored.
- No client secret or token is printed, logged or committed.
- No email is sent during setup, testing or verification.
- A live send test needs a test address you provide and an explicit
  confirmation; it is not automated.

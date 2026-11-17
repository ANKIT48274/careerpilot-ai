# Gmail OAuth implementation plan

Status: **implemented on 2026-11-17** (see the "Implementation notes" section at
the end). The plan below is kept as the record of what was agreed before the
code was written; it was originally a proposal.

## 0. Implementation notes

- Modules: `careerpilot/gmail/{auth,client,send,replies}.py`,
  `careerpilot/delivery.py`.
- The flow mirrors `InstalledAppFlow.run_local_server` (loopback + PKCE) using the
  standard library, because `google-auth-oauthlib` is not installed and system
  pip is blocked by PEP 668. `google-auth` and `google-api-python-client` were
  already present.
- CLI: `careerpilot gmail status|connect|sync|revoke`, plus
  `careerpilot outreach send|providers`.
- Schema v4 adds `gmail_message` (metadata only).
- Tests: `tests/test_gmail.py` (30 tests, all offline fakes). No live Google
  call has been made and no token exists yet.
- Not enabled: sending requires `CAREERPILOT_GMAIL_SEND_ENABLED=true` and an
  approved draft; SMTP is unchanged and still selectable.

## 1. Audit result that this plan is based on

Read-only inspection of `~/careerpilot-ai` on 2026-11-17 found:

| Question | Answer |
| --- | --- |
| Gmail OAuth implemented? | No |
| `InstalledAppFlow` used? | No |
| `run_local_server` used? | No |
| Web OAuth callback route? | No — the FastAPI app has no `/oauth/*` route |
| Required redirect URI | None exists; nothing can be determined from code |
| Authorized JavaScript origin | None; no browser token flow exists |
| Client type to create | Undetermined by the current code |
| `gmail.send` / `gmail.readonly` in code | Neither appears anywhere |
| Email sending today | SMTP with username/password, blocked unless `CAREERPILOT_SMTP_*` is set and a draft is approved with `SEND` |

`google-auth`, `google-auth-oauthlib` and `google-api-python-client` are not
dependencies, so OAuth is not merely unconfigured — it is absent.

## 2. Recommended shape

**Desktop application OAuth client + `InstalledAppFlow` + loopback callback.**
This matches a single-user, local, CLI-and-dashboard tool:

- Google's desktop clients do not require pre-registered redirect URIs; a
  loopback `http://127.0.0.1:<ephemeral-port>/` is accepted at runtime.
- No client secret ever reaches a browser.
- No public callback endpoint or extra FastAPI route is needed.
- No authorized JavaScript origin is required, because there is no browser-side
  Google Sign-In.

A Web application client is only correct if the dashboard itself becomes the
redirect handler (`https://…/oauth/callback` or `http://127.0.0.1:8765/oauth/callback`
registered exactly). That adds an exposed callback route and CSRF/state handling
for no benefit here. Rejected unless a real requirement appears.

### Google Cloud console configuration

```
Project              : careerpilot-ai-515016
API                  : Gmail API (enable it first)
OAuth client type    : Desktop app
Redirect URIs        : none (loopback handled at runtime)
Authorized JS origins: none
Scopes               : https://www.googleapis.com/auth/gmail.send
                       https://www.googleapis.com/auth/gmail.readonly
Consent screen       : External, Testing, candidate account as a test user
```

Operational notes, stated so they are not surprises later:

- `gmail.readonly` is a **restricted** scope. In Testing status with a test user
  this works, but refresh tokens for sensitive/restricted scopes expire after
  **7 days**, so re-consent is expected. Publishing externally would require
  Google verification.
- `gmail.send` is a sensitive scope. It does not grant read access.
- Downloading the client JSON is the candidate's action; it must never be
  committed, printed, or copied into the source tree.

## 3. Proposed modules

```
careerpilot/gmail/
├── __init__.py
├── auth.py        # InstalledAppFlow, token load/save/refresh, revoke, status
├── client.py      # thin wrapper over the Gmail API (send, drafts, history)
├── replies.py     # reply detection via historyId + message headers
└── models.py      # typed connection status
```

Nothing is added to the Resume Harness. Nothing imports the harness.

### Configuration (names only, values stay in `.env`)

| Variable | Purpose |
| --- | --- |
| `CAREERPILOT_GMAIL_CLIENT_FILE` | Path to the desktop client JSON, mode `0600` |
| `CAREERPILOT_GMAIL_TOKEN_PATH` | Token cache, default `~/careerpilot-data/secrets/gmail_token.json` |
| `CAREERPILOT_GMAIL_ACCOUNT` | Expected Gmail address, verified after consent |
| `CAREERPILOT_GMAIL_SEND_ENABLED` | Default `false`; sending stays blocked until true **and** an explicit confirmation |

### Token storage rules

- Token cache lives in the private data directory (`0600`, directory `0700`),
  never in the source tree.
- Tokens are never logged, printed, returned by an API, or written to the audit
  table. Status output reports only account, scopes and expiry.
- `backup export` (JSON) must exclude the token. ZIP backups include the private
  data directory, so they inherit its permissions and are already `0600`; the
  manifest names the file without its contents.
- `revoke` calls Google's revocation endpoint, deletes the cache, and writes an
  audit event.

## 4. Flow

1. `careerpilot gmail connect` runs `InstalledAppFlow.from_client_secrets_file`
   with the two scopes, then `run_local_server(port=0, open_browser=False)`.
   The printed URL is opened by the candidate.
2. On success the account address is read from the userinfo/id_token and compared
   with `CAREERPILOT_GMAIL_ACCOUNT` when set. Mismatch fails closed.
3. Refresh is automatic on each use; failure surfaces as
   `reauthorisation required` rather than an exception trace.
4. `careerpilot gmail status` reports: configured, connected, account, scopes,
   token expiry, send enabled, last reply sync.
5. `careerpilot gmail revoke` revokes and deletes the cache.

### Sending

Reuses the existing approval model exactly:

1. Draft exists **and** status is `approved` (unchanged code path).
2. `CAREERPILOT_GMAIL_SEND_ENABLED=true`.
3. Explicit confirmation string (the current `SEND` phrase).
4. One recipient, one message per call; no batching, no mailing lists.
5. The send result records `send_method='gmail_api'`, the Gmail message id, and a
   communication-log row. A retry reuses a local idempotency key so a duplicate
   send is refused rather than repeated.

### Reply detection

- After each successful send, store the returned `threadId` and the mailbox
  `historyId` watermark.
- `users.history.list` from the watermark returns new messages in tracked
  threads; only headers and a short snippet are stored.
- A reply becomes a `communication_log` row (`direction='inbound'`) and moves the
  draft to `replied`. Anything ambiguous stays "unverified" rather than guessed.

## 5. Coexistence with SMTP (no removal)

SMTP stays as-is. A provider selection is introduced instead of a replacement:

| Provider | Behaviour |
| --- | --- |
| `smtp` (current) | Unchanged; default when SMTP variables are set |
| `gmail_api` | New; used only when explicitly selected and connected |
| `none` (default) | Draft/`.eml` export only |

Migration sequence, each step gated on tests:

1. Add the Gmail module behind a flag; SMTP untouched.
2. Add provider selection with a fail-closed default (`none`).
3. Run both paths against mocked transports in tests.
4. Prove a real send only after explicit candidate approval of recipient,
   subject, body and attachment.
5. Remove SMTP only if the candidate asks, after a documented rollback path.

## 6. Testing plan (offline)

- `auth`: token load/save/refresh/revoke against a fake credentials object;
  wrong-account rejection; missing-scope detection; no secret in logs.
- `client`: send build, idempotency refusal, error mapping; Gmail mocked with
  `httpx.MockTransport`-style fakes, never a live call.
- `replies`: history watermark, thread matching, duplicate suppression.
- `status`: never returns token material.
- Security tests: token file permissions, path traversal on the client file,
  redaction in CLI/JSON output.

No test may create real credentials, contact Google, or send mail.

## 7. Dependency additions (when implementation is approved)

```toml
google-auth
google-auth-oauthlib
google-api-python-client
```

These are not installed today. Adding them is part of implementation, not of
this audit.

## 8. Acceptance criteria before this is called implemented

1. `gmail status` shows disconnected state cleanly with no credentials.
2. Consent with the two scopes succeeds and the token file is `0600`.
3. `gmail revoke` removes access and the cache.
4. Draft export still works with no Gmail account configured.
5. Sending is impossible unless all four gates pass.
6. Reply sync records only what the API returns.
7. SMTP path unchanged and still tested.
8. No token, secret or client JSON appears in logs, JSON output or git.

## 9. Explicit non-goals

- No Gmail password storage.
- No "less secure apps" path.
- No IMAP scraping.
- No automatic sending, bulk outreach, or scheduled cold email.
- No reading mailboxes for anything other than tracked reply threads.

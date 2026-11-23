# LinkedIn through the Composio MCP gateway

Checked **2026-11-18** against the real Composio tool catalogue, the real
LinkedIn account, the OpenCode V2 configuration and CareerPilot's own code.

## Two links, reported separately

| Link | Owner | What CareerPilot can see |
| --- | --- | --- |
| OpenCode ↔ Composio | OpenCode | the `composio` server in `~/.config/opencode/opencode.json` |
| Composio ↔ LinkedIn | Composio | nothing; the OAuth token never reaches CareerPilot |

An OpenCode-connected LinkedIn account is **not** a CareerPilot backend
connection by itself. MCP is only reachable from an MCP client, so the agent
path stays agent-assisted. Since 2.1.0 there is also a real backend link:
CareerPilot's Python process calls Composio's **REST API** with a project API
key, using the same authorised connected account, and only through a read-only
allow-list. Tokens never reach CareerPilot in either path.

The OpenCode agent still performs each authorised MCP read and hands the
sanitised result over with `careerpilot linkedin record-*`.

## Verified state (2026-11-18)

| Capability | State | What proved it |
| --- | --- | --- |
| Composio MCP server | `LIVE_TESTED` | real tool calls returned data through the gateway |
| LinkedIn OAuth | `AUTHORIZED` | consent completed; Composio does not expose the granted scope list over MCP |
| LinkedIn account identity | `LIVE_TESTED` | `LINKEDIN_WHO_AM_I` returned the member, e-mail and sub |
| Profile retrieval | `LIVE_TESTED` | `LINKEDIN_GET_MY_INFO` returned name, headline, profile URL and picture |
| Post retrieval | `BLOCKED` | `LINKEDIN_GET_POST_CONTENT` returned `403 Forbidden` for three real public posts |
| Job discovery | `BLOCKED` | the paid `job_search` instant account is out of credits |
| Job details | `BLOCKED` | same toolkit, same wallet |
| Recruiter messaging | `NOT_AVAILABLE` | no messaging tool exists in the authorised toolkit |
| Application submission | `NOT_AVAILABLE` | no application tool exists; submitting is never automated |
| Python backend | `LIVE_TESTED` | connected with the workspace consumer key; `LINKEDIN_WHO_AM_I` and `LINKEDIN_GET_MY_INFO` succeeded from Python |

`careerpilot linkedin status` prints this table from the stored record, not from
tool names.

### Why post retrieval is blocked

The toolkit's only post reader is `LINKEDIN_GET_POST_CONTENT`, which needs a
post URN; there is no "list my posts" tool, so the URN must come from a URL the
candidate supplies. Three real public posts were tried as both
`urn:li:ugcPost:` and `urn:li:share:` and every call returned
`403 Forbidden: you don't have permission to access this post`.

That is a permission result, not a missing input: LinkedIn restricts member-post
reads to approved partner programmes. A second path confirms it: a direct
`GET /rest/posts?q=author` through the same connected account returns
`ACCESS_DENIED: Not enough permissions to access:
partnerApiPostsExternal.FINDER-author`. The managed Composio grant does not carry
that partner access, so neither re-consenting nor a broader write scope would
fix it. A successful call is still possible if the grant is later extended; a
recorded success replaces the failure automatically
(`test_a_later_success_replaces_the_failure`).

### Why job discovery is blocked

The LinkedIn toolkit has **no** job tool. Composio lists a separate
`job_search` toolkit whose `JOB_SEARCH_JOBS_API_LINKEDIN_SEARCH_JOBS` and
`JOB_SEARCH_JOBS_API_LINKEDIN_GET_JOB` actions read LinkedIn listings through a
third-party RapidAPI provider on a Composio **instant account**. That is not the
candidate's LinkedIn authorization.

Both calls were attempted and both were refused before reaching the provider:

> The user's Composio wallet is out of credits, so Instant calls are paused.

Price when funded: **$0.005 per 10 requests, 60% discount** (about
**$0.0002 per call**). Two ways forward, both needing the candidate:

1. add credits at
   `https://dashboard.composio.dev/~/org/connect/team/budget?add-funds=true`;
2. connect an own RapidAPI account for `job_search`.

Nothing is purchased automatically. **Decision (2026-11-18):** the candidate
chose to keep the free sources (Gmail alerts, Naukri exports, manual URLs) and
not fund `job_search`; the two job rows stay `BLOCKED` with that reason until
the wallet is funded.

### Why messaging and application submission are unavailable

No tool in the authorised LinkedIn toolkit sends messages, invites connections or
submits applications. Even if one appeared, CareerPilot's policy forbids using
it, so the rows would read `BLOCKED`, never `CONNECTED`.

## Python backend link (Composio REST or MCP)

The backend accepts either credential the candidate actually has:

| Key | Starts with | Transport | Header |
| --- | --- | --- | --- |
| Project API key | `ak_` | REST `POST /api/v3/tools/execute/{tool_slug}` | `x-api-key` |
| Workspace consumer key | `ck_` | MCP `https://connect.composio.dev/mcp` (`initialize`, then `tools/call`) | `x-consumer-api-key` |

The `ck_` key is the one under **Settings → Sessions & API Key** in the
workspace; it is designed for MCP clients, so the backend speaks the same
Streamable-HTTP MCP protocol and uses `COMPOSIO_MULTI_EXECUTE_TOOL` internally.
A `uak_...` user key is refused with the header it would need.

**Credential storage:** `COMPOSIO_API_KEY` in the environment, or a key file at
`~/.config/careerpilot/composio_api_key` with mode `0600`. The key is never
stored in the database, never logged, and is redacted from error messages.
`tests/conftest.py` points every test at a nonexistent key file so the suite can
never use the operator's real key.

**Allow-list:** 16 LinkedIn `read` slugs only. A slug naming a write action is
refused before any HTTP request, and the paid `job_search` tools are excluded so
the backend cannot spend credits. No retries: one call, one result.

```bash
careerpilot linkedin backend-status    # offline; key present? account stored?
careerpilot linkedin backend-connect   # verify with WHO_AM_I, then store
careerpilot linkedin backend-test      # one real profile read
```

A successful backend call is recorded through the same `record-live-test` gate,
so `Account identity` and `Profile retrieval` become `LIVE_TESTED` with backend
evidence. `careerpilot linkedin status` and `/connections` show the backend as a
separate line, for example:
`connected via Composio MCP with the workspace consumer key (read-only) as Ankit patidar`.

On 2026-11-18 the backend was connected with the workspace `ck_` key and
`LINKEDIN_WHO_AM_I` / `LINKEDIN_GET_MY_INFO` both succeeded from Python.

This does not change the blocked rows: post reads still return LinkedIn's
`403`/partner error, and job reads still need `job_search` credits. The backend
is not scheduled or polled, so it cannot burn quota in the background.

## Verified tool catalogue

Composio's LinkedIn toolkit exposes **29 tools**: **16 read**, **13 write**.
Two additional `job_search` reads are catalogued because they were inspected and
attempted; they are marked `composio_instant` and `paid`.

| Read tools (usable by the agent, one call at a time) | Write tools (never called) |
| --- | --- |
| `LINKEDIN_WHO_AM_I`, `LINKEDIN_GET_MY_INFO`, `LINKEDIN_GET_PERSON` | `LINKEDIN_CREATE_LINKED_IN_POST` |
| `LINKEDIN_GET_COMPANY_INFO`, `LINKEDIN_GET_SHARE_STATS` | `LINKEDIN_CREATE_ARTICLE_OR_URL_SHARE` |
| `LINKEDIN_GET_ORG_PAGE_STATS`, `LINKEDIN_GET_NETWORK_SIZE` | `LINKEDIN_CREATE_VIDEO_POST` |
| `LINKEDIN_GET_POST_CONTENT`, `LINKEDIN_LIST_REACTIONS` | `LINKEDIN_CREATE_COMMENT_ON_POST`, `LINKEDIN_DELETE_COMMENT` |
| `LINKEDIN_GET_GROUP_DEFINITION` | `LINKEDIN_DELETE_LINKED_IN_POST`, `LINKEDIN_DELETE_POST` |
| `LINKEDIN_GET_IMAGE`, `LINKEDIN_GET_IMAGES`, `LINKEDIN_GET_VIDEOS` | `LINKEDIN_DELETE_UGC_POST` |
| `LINKEDIN_GET_AD_TARGETING_FACETS`, `LINKEDIN_GET_AUDIENCE_COUNTS` | `LINKEDIN_INITIALIZE_IMAGE_UPLOAD`, `LINKEDIN_REGISTER_IMAGE_UPLOAD` |
| `LINKEDIN_SEARCH_AD_TARGETING_ENTITIES` | `LINKEDIN_INITIALIZE_DOCUMENT_UPLOAD`, `LINKEDIN_UPLOAD_DOCUMENT` |
| | `LINKEDIN_UPLOAD_VIDEO` |

What the LinkedIn toolkit does **not** contain:

- no job search, no job details, no job alerts;
- no recruiter or member messaging;
- no job application or Easy Apply;
- no feed or connection-request read.

`LINKEDIN_GET_GROUP_DEFINITION` needs approved-partner access; the ad tools need
a LinkedIn Marketing API account and are a separate `linkedin_ads` toolkit.

## Scope warning

Composio's managed LinkedIn OAuth app covers the whole toolkit, write tools
included, so the consent screen can ask for `w_member_social`. The grant was
approved by the candidate on 2026-11-18. Composio does not report the granted
scope list through MCP; the `403` on post reads is the only observable evidence
about which reads the grant allows.

CareerPilot's rule is unchanged:

> If a consent screen asks for broad write access that a read-only career
> workflow does not need, stop and decide before approving.

There is no read-only-only LinkedIn auth configuration in Composio's managed
app, and LinkedIn restricts member-post reads to approved partners, so a private
OAuth app would not unlock them either.

## Configuration

`opencode mcp list` reports `✓ composio connected`. The server is global, remote
and OAuth-based; no token is stored in `opencode.json`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "snapshots": false,
  "mcp": {
    "servers": {
      "composio": {
        "type": "remote",
        "url": "https://connect.composio.dev/mcp"
      }
    }
  }
}
```

CareerPilot validates the file with a JSON parser and counts duplicate servers.
It never writes to that file.

## Commands

```bash
careerpilot linkedin status
careerpilot linkedin record-catalog --file catalogue.json --confirm RECORD
careerpilot linkedin record-connection --file connection.json --confirm RECORD
careerpilot linkedin record-live-test --file test.json --confirm RECORD
careerpilot linkedin import-post --file post.txt --url "<public post URL>" --confirm IMPORT
careerpilot linkedin import-job --url "<job URL>" --title "SOC Analyst L1" \
  --company "Acme Security" --description-file jd.txt
```

`record-live-test` refuses a tool that is not in the recorded catalogue, a tool
classified `write`, or a success without an evidence string. A **failure** may
be recorded and is shown as `BLOCKED` with the tool's own error, so the dashboard
never hides a refusal behind "available but untested". `import-job` requires the
title and company from the candidate; CareerPilot never fills them in.

## Dashboard states

`careerpilot connections` and `/connections` report these independently:

`Composio MCP server`, `LinkedIn OAuth`, `LinkedIn account identity`,
`Profile retrieval`, `Post retrieval`, `Job discovery`, `Job details`,
`Recruiter messaging`, `Application submission`.

A capability is `LIVE_TESTED` only after a recorded call to a catalogue tool
classified `read`. `AUTHORIZED` means the tool exists and the account is
authorized but no call has been made. `BLOCKED` means the last call failed or
the only tool is a write action. `NOT_AVAILABLE` means the toolkit has no such
tool. Write tools are `BLOCKED`, never `CONNECTED`.

The platform row is `LIVE_TESTED` only when every read row is live; otherwise it
is `PARTIALLY_AVAILABLE`.

## What still comes from elsewhere

- **Job discovery:** Gmail alert emails, Naukri exports and candidate-supplied
  public URLs. The `job_search` toolkit is an optional paid add-on, not a
  replacement for those sources.
- **Hiring posts:** `careerpilot posts` / `linkedin import-post` on text the
  candidate supplies.
- **Applications:** the candidate submits on LinkedIn; CareerPilot prepares the
  record and the Resume Harness packet.
- **Messaging:** not automated at all.

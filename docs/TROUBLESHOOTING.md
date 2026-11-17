# Troubleshooting

## Environment

### `python: command not found`

Use `python3`. This machine has no `python` executable.

### Dashboard refuses to start

The dashboard blocks startup when:

- `CAREERPILOT_DASHBOARD_PASSWORD` is missing, shorter than 10 characters, or a
  placeholder;
- `CAREERPILOT_SESSION_SECRET` is missing or shorter than 16 characters.

Check with:

```bash
python3 scripts/careerpilot doctor
sed -n 's/^CAREERPILOT_DASHBOARD_PASSWORD=//p' .env
```

### Login says "Too many attempts"

Six failed attempts in five minutes trigger a five-minute lockout per client
address. Wait, then retry with the password from `.env`.

### Lost the dashboard password

Edit `.env`, set a new long password, and restart the dashboard. There is no
password database to reset.

## Data

### `doctor` reports the data directory inside the source tree

Move `CAREERPILOT_DATA_DIR` outside `~/careerpilot-ai` (default
`~/careerpilot-data`) and re-run `init`.

### `database is locked`

A scheduler run or another CLI process holds the write lock. Check:

```bash
python3 scripts/careerpilot scheduler status
```

Wait for the run to finish or remove a stale lock only after confirming no run
is active. The lock expires after `scheduler.max_run_minutes`.

### Restore refuses the archive

Restore requires `--confirm "RESTORE"` and a ZIP created by `backup create`
(with `careerpilot.db` and `manifest.json`). A safety backup is written first.

## Discovery

### No jobs found

- Run `python3 scripts/careerpilot sources test` to check boards.
- Try `jobs scan --limit 100 --dry-run` and inspect counts per source.
- The title gate and location/experience filters are strict by design. A board
  may genuinely have no early-career India role today.
- Broken careers pages were removed; add a working official URL before enabling
  a new one.

### A connector returns HTTP 429

Company research and some sites rate-limit. The scan records the error and
continues with other sources. Retry later; do not lower the delay or add
parallel requests.

### Ashby/OpenAI scan is slow

The OpenAI board is about 14 MB of JSON. `security.max_response_bytes` is set to
32,000,000 to allow it. This is expected; run it less often or disable the Ashby
source if it is not useful.

### A restricted platform is refused

LinkedIn, Naukri, Indeed, Foundit, Instahyre, Cutshort, and Wellfound cannot be
automated. Use job-alert emails/feeds or paste the job details through manual
import.

## Matching

### Score seems low

Open the job detail or `jobs show`. The breakdown shows each category and the
missing list. Common causes: missing mandatory skills, a location outside the
preferred list, a seniority signal, or a stale posting.

### Score is not an ATS score

Correct. CareerPilot reports a transparent relevance score. It is not an ATS
score and not a prediction of an employer decision.

### Profile is stale or missing

```bash
python3 scripts/careerpilot profile status --refresh
```

If the harness is unavailable, CareerPilot uses the last cache or
`profile_projection.json`. Create a manual template with:

```bash
python3 scripts/careerpilot profile init-manual
```

Fill it only with verified facts. `source: manual` is recorded in match results.

## Resume Harness

### `resume status` says blocked

Check `RESUME_HARNESS_DIR`, `RESUME_HARNESS_PYTHON`, and that
`scripts/rh.py person list` works in the harness. Set
`RESUME_HARNESS_PERSON` if more than one person exists.

### `resume attach` exits with code 3

The reference path did not exist or was not absolute. Pass the absolute path to
the generated resume. CareerPilot will not mark an unverified reference as
ready.

### I need the harness to build the resume

CareerPilot does not run the harness workflow. Use the job packet with the
harness's normal process, then attach the result.

## Outreach

### Approval fails

Approval needs:

- a recipient email (for email drafts);
- a non-empty subject and body;
- `--confirm APPROVE`.

### Sending is blocked

Email sending is intentionally unconfigured. CareerPilot exports `.eml` files
for manual sending. Enabling SMTP requires explicit configuration and approval
and is not part of the default installation.

### A draft cannot be edited

Approved and sent drafts are immutable. Create a new draft instead.

## Automation

### Scheduler is disabled

This is the default. Run a dry run first, then install and enable with the exact
confirmation:

```bash
python3 scripts/careerpilot scheduler run --dry-run
python3 scripts/careerpilot scheduler install
python3 scripts/careerpilot scheduler enable --confirm "ENABLE SCHEDULER"
```

### systemd timer does not run

Check:

```bash
systemctl --user status careerpilot-daily.timer
journalctl --user -u careerpilot-daily.service -n 100
```

The unit uses the project path and `python3`. Re-run `scheduler install` after
moving the project.

## Backups

### Where are backups?

`$CAREERPILOT_DATA_DIR/backups/careerpilot-backup-<timestamp>.zip`.

### Verify a backup

The create command verifies the archive and prints `verified=True`. To inspect:

```bash
unzip -l <backup.zip>
```

## Still stuck

```bash
python3 scripts/careerpilot doctor
python3 scripts/careerpilot status
python3 -m pytest -q
```

Do not edit the private data directory by hand. Use the CLI or dashboard so
audit events and backups stay consistent.

# Installation

## Supported environment

| Item | Requirement |
| --- | --- |
| OS | Linux (tested on a Debian-family desktop) |
| Python | 3.10 or newer; this machine uses `python3` (there is no `python`) |
| Disk | A few hundred MB for data, packets, reports, and backups |
| Optional | `notify-send` for desktop notifications |
| Optional | Resume Harness at `~/resume-harness` |

No virtual environment is required because the project is run from its source
directory through `scripts/careerpilot` and the dependencies are available to
the system Python. If you prefer a virtual environment, create one and install
the project with `pip install -e ".[dev]"`.

## 1. Place the project

The expected location is `~/careerpilot-ai`. Private data must live outside this
directory (default: `~/careerpilot-data`).

```bash
cd ~/careerpilot-ai
```

## 2. Run the one-time bootstrap

```bash
./scripts/bootstrap.sh
```

The script:

1. Creates `.env` with a generated dashboard password and session secret
   (mode `0600`) if `.env` does not exist.
2. Creates the private data directory and SQLite database.
3. Seeds sources, companies, and candidate preferences from `config/*.yaml`.
4. Runs `careerpilot doctor`.

If you prefer to do it manually:

```bash
cp .env.example .env
# edit .env: set a strong password, a 32+ character session secret,
# and the correct data directory
python3 scripts/careerpilot init
python3 scripts/careerpilot doctor
```

## 3. Verify

```bash
python3 scripts/careerpilot config-check
python3 scripts/careerpilot status
python3 scripts/careerpilot sources test
```

`doctor` checks Python, the data directory, the database, configuration, the
dashboard password, the session secret, and the Resume Harness interface. A
missing or unreadable Resume Harness is a warning, not a hard failure: matching
falls back to a cached projection or the manual projection file.

## 4. First discovery run

```bash
python3 scripts/careerpilot jobs scan --limit 100
python3 scripts/careerpilot jobs analyze
python3 scripts/careerpilot jobs list --order match --min-score 55
```

`scan --dry-run` fetches and filters without writing to the database.

## 5. Start the dashboard

```bash
./scripts/run-dashboard
# http://127.0.0.1:8765
```

Read the generated password with:

```bash
sed -n 's/^CAREERPILOT_DASHBOARD_PASSWORD=//p' .env
```

The dashboard refuses to start when the password is missing/weak or the session
secret is shorter than 16 characters.

## 6. Enable automation (optional, explicit)

Automation is disabled by design.

```bash
python3 scripts/careerpilot scheduler run --dry-run   # must succeed first
python3 scripts/careerpilot scheduler install
python3 scripts/careerpilot scheduler enable --confirm "ENABLE SCHEDULER"
```

This installs a systemd user timer that ticks every hour. In the default
`when_available` mode the run starts whenever the machine is on and 24 hours
have passed since the last successful run, so a laptop that is off at a fixed
time still gets its daily run on the next boot. A manual
`careerpilot scheduler run` always runs immediately; the timer passes
`--respect-interval` so hourly ticks stay quiet. Disable it with:

```bash
python3 scripts/careerpilot scheduler disable --confirm "DISABLE SCHEDULER"
```

## Updating

```bash
cd ~/careerpilot-ai
python3 scripts/careerpilot backup create
# replace the source tree, then:
python3 scripts/careerpilot init          # applies schema migrations
python3 scripts/careerpilot doctor
```

Never point `CAREERPILOT_DATA_DIR` at the source tree or at the Resume Harness
data directory.

## Removing CareerPilot

```bash
python3 scripts/careerpilot backup create
python3 scripts/careerpilot backup delete --confirm "DELETE ALL CAREERPILOT DATA"
rm -f .env
```

`backup delete` writes a safety backup before deleting. Delete that backup
manually if you want the data gone completely.

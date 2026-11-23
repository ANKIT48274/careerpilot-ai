#!/usr/bin/env bash
# One-command setup for a new machine.
#
#   ./install.sh              core + Gmail API support
#   ./install.sh --browser    also install Playwright + Chromium (ATS forms)
#
# It creates .venv, installs dependencies, writes .env with local secrets,
# initialises the private data directory and runs the environment check.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

WITH_BROWSER=0
for arg in "$@"; do
  case "$arg" in
    --browser|--full) WITH_BROWSER=1 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

PY="${PYTHON:-python3}"
"$PY" - <<'PY' || { echo "Python 3.10 or newer is required (found $("$PY" -V 2>&1))." >&2; exit 1; }
import sys
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
PY

echo "==> Python $("$PY" -V 2>&1 | awk '{print $2}')"
if [ ! -d .venv ]; then
  echo "==> Creating .venv"
  "$PY" -m venv .venv
fi
# shellcheck disable=SC1091
. .venv/bin/activate

echo "==> Installing CareerPilot"
python -m pip install --quiet --upgrade pip
if [ "$WITH_BROWSER" = "1" ]; then
  python -m pip install --quiet -e ".[gmail,browser]"
else
  python -m pip install --quiet -e ".[gmail]"
fi

if [ "$WITH_BROWSER" = "1" ]; then
  echo "==> Installing the Chromium browser for Playwright"
  python -m playwright install chromium
fi

echo "==> Bootstrapping .env, data directory and database"
bash scripts/bootstrap.sh

cat <<'DONE'

Done. Day-to-day commands (the venv is .venv; activate it first):
  . .venv/bin/activate
  careerpilot doctor
  careerpilot jobs scan --limit 100
  careerpilot jobs list
  careerpilot dashboard                # http://127.0.0.1:8765
  careerpilot scheduler install
  careerpilot scheduler enable --confirm "ENABLE SCHEDULER"

The scheduler stays off until you type that phrase. Nothing is submitted
without a per-run confirmation or an enabled rule_based policy.
DONE

#!/usr/bin/env bash
# Offline demo: no network, no account, no real data. Every command below is a
# real CLI call against a throwaway data directory.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-python3}"

DEMO_DIR="${CAREERPILOT_DATA_DIR:-$(mktemp -d)/careerpilot-demo}"
export CAREERPILOT_DATA_DIR="$DEMO_DIR"
export CAREERPILOT_DASHBOARD_USER=demo
export CAREERPILOT_DASHBOARD_PASSWORD="demo-only-password-not-for-real-use"
export CAREERPILOT_SESSION_SECRET="demo-only-session-secret-not-for-real-use"
export RESUME_HARNESS_DIR="${RESUME_HARNESS_DIR:-$HOME/resume-harness-missing}"

BOLD=$'\e[1m'; DIM=$'\e[2m'; CYAN=$'\e[36m'; GREEN=$'\e[32m'; RESET=$'\e[0m'
PAUSE="${DEMO_PAUSE:-1.6}"

step() {
  printf '\n%s%s▌ %s%s\n' "$BOLD" "$CYAN" "$1" "$RESET"
  printf '%s$ %s%s\n' "$DIM" "$2" "$RESET"
  sleep 0.4
}
pause() { sleep "$PAUSE"; }

clear
trap 'tput cnorm 2>/dev/null || true' EXIT
tput civis 2>/dev/null || true        # no blinking cursor in the recording
printf '%s%s' "$BOLD" "$CYAN"
cat <<'BANNER'
   ______                           ____ ___ _       ___    ____
  / ____/___ _________  ____  ___  / __ \ (_) |_    /   |  /  _/
 / /   / __ `/ ___/ _ \/ __ \/ _ \/ /_/ / / / __/  / /| |  / /
/ /___/ /_/ / /  /  __/ /_/ /  __/ ____/ / / /_   / ___ |_/ /
\____/\__,_/_/   \___/ .___/\___/_/   /_/_/\__/  /_/  |_/___/
                    /_/
BANNER
printf '%s' "$RESET"
printf '%sAutonomous job discovery, explainable matching, gated apply.%s\n' "$DIM" "$RESET"
printf '%sOffline demo — throwaway data directory, no account, no network.%s\n' "$DIM" "$RESET"
pause

step "1/7  Create the private data directory and database" "careerpilot init"
"$PY" scripts/careerpilot init
pause

step "2/7  Check the environment and integrations" "careerpilot doctor"
"$PY" scripts/careerpilot doctor || true
pause

step "3/7  Import sample postings (manual import, no scraping)" "careerpilot jobs import --file demo/sample-jobs.json"
"$PY" scripts/careerpilot jobs import --file demo/sample-jobs.json
pause

step "4/7  List the tracked jobs" "careerpilot jobs list"
"$PY" scripts/careerpilot jobs list
pause

step "5/7  Show the automation policy and its gates" "careerpilot apply policy show"
"$PY" scripts/careerpilot apply policy show
pause

step "6/7  Show the schedule (runs when the machine is available)" "careerpilot scheduler status"
"$PY" scripts/careerpilot scheduler status | grep -v "systemd_" || true
pause

step "7/7  Build today's digest from database facts" "careerpilot reports daily"
"$PY" scripts/careerpilot reports daily
pause

printf '\n%s%sDone.%s Real use: ./install.sh, then careerpilot doctor.\n' "$BOLD" "$GREEN" "$RESET"
printf '%sThe daily timer only sends after you type ENABLE SCHEDULER.%s\n\n' "$DIM" "$RESET"
sleep "${DEMO_HOLD:-3}"

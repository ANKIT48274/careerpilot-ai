#!/usr/bin/env bash
# One-time local bootstrap: creates .env with local secrets, initialises the
# private data directory and database, and runs the environment check.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
DATA_DIR="${CAREERPILOT_DATA_DIR:-$HOME/careerpilot-data}"

if [ ! -f .env ]; then
  python3 - "$ROOT" "$DATA_DIR" <<'PY'
import secrets, sys
from pathlib import Path

root = Path(sys.argv[1]); data = sys.argv[2]
env = root / ".env"
env.write_text(
    "CAREERPILOT_DATA_DIR={data}\n"
    "CAREERPILOT_DASHBOARD_USER={user}\n"
    "CAREERPILOT_DASHBOARD_PASSWORD={pw}\n"
    "CAREERPILOT_SESSION_SECRET={secret}\n"
    "CAREERPILOT_HOST=127.0.0.1\n"
    "CAREERPILOT_PORT=8765\n"
    "RESUME_HARNESS_DIR={rh}\n"
    "RESUME_HARNESS_PYTHON=python3\n"
    "RESUME_HARNESS_PERSON=\n".format(
        data=data,
        user=__import__("os").environ.get("USER") or "careerpilot",
        pw=secrets.token_urlsafe(18),
        secret=secrets.token_urlsafe(32),
        rh=str(Path.home() / "resume-harness"),
    ),
    encoding="utf-8",
)
env.chmod(0o600)
print(f"Created {env} with a generated dashboard password.")
print("Read it with:  sed -n 's/^CAREERPILOT_DASHBOARD_PASSWORD=//p' .env")
PY
else
  echo "Using existing .env"
fi

chmod +x scripts/careerpilot 2>/dev/null || true
python3 scripts/careerpilot init
echo
python3 scripts/careerpilot doctor || true
echo
echo "Next:"
echo "  python3 scripts/careerpilot sources test"
echo "  python3 scripts/careerpilot jobs scan --limit 100"
echo "  python3 scripts/careerpilot jobs analyze"
echo "  python3 scripts/careerpilot dashboard"

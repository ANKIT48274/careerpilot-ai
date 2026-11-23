"""The candidate's own contact details, kept out of the repository.

An application form needs a name, an email address and a phone number. Those
values are personal data, so they never live in ``config/settings.yaml`` (which
is committed) and are never printed. They are read from a private file with
mode ``0600`` inside the data directory:

    <data_dir>/secrets/contact.json

On first use the file is derived from facts the project already holds — the
signature name from the application policy, the connected Gmail address, the
candidate's own WhatsApp number and the LinkedIn profile stored for the LinkedIn
backend. Nothing is invented: a field with no known source stays empty and the
form question stays open.

Only the field names are ever reported, never the values.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

CONTACT_REL = Path("secrets") / "contact.json"
FIELDS = (
    "first_name", "last_name", "full_name", "email", "phone",
    "country", "state", "city", "postcode", "address",
    "linkedin", "github", "portfolio", "current_company",
)
REQUIRED = ("full_name", "email")


def contact_path(settings) -> Path:
    return Path(settings.data_dir) / CONTACT_REL


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def normalise_phone(value: Any) -> str:
    """Return an E.164 number when one is recognisable, else the digits as typed."""
    digits = re.sub(r"\D", "", str(value or ""))
    if not digits:
        return ""
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 10:          # a bare Indian mobile number
        digits = "91" + digits
    return f"+{digits}"


def split_name(full_name: str) -> tuple[str, str]:
    parts = _clean(full_name).split()
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def _from_preferences(db) -> dict[str, str]:
    """Facts already on record here, never read from the resume harness."""
    from .store import get_preference

    derived: dict[str, str] = {}
    policy = get_preference(db, "apply_policy") or {}
    full_name = _clean(policy.get("signature_name"))
    if full_name:
        derived["full_name"] = full_name
        derived["first_name"], derived["last_name"] = split_name(full_name)

    gmail = get_preference(db, "gmail") or {}
    account = _clean(gmail.get("account"))
    if account:
        derived["email"] = account

    raw_number = os.environ.get("CAREERPILOT_WHATSAPP_WEB_NUMBER", "").strip()
    if raw_number:
        derived["phone"] = normalise_phone(raw_number)

    linkedin = ((get_preference(db, "linkedin_mcp") or {}).get("identity") or {})
    profile_url = _clean(linkedin.get("profile_url"))
    if profile_url:
        derived["linkedin"] = profile_url

    # The candidate's own primary search location is a real place, not an
    # invented street address; a street line is never derived.
    from .store import candidate_preferences

    locations = candidate_preferences(db).get("locations") or []
    home = next((loc for loc in locations if isinstance(loc, dict) and loc.get("priority") == 1),
                locations[0] if locations else None)
    if isinstance(home, dict):
        if _clean(home.get("region")):
            derived.setdefault("state", _clean(home.get("region")))
        if _clean(home.get("city")):
            derived.setdefault("city", _clean(home.get("city")))
        if _clean(home.get("country")):
            derived.setdefault("country", _clean(home.get("country")))
    return derived


def load_contact(settings, db=None) -> dict[str, str]:
    """Stored contact details, with any missing field derived from known facts."""
    stored: dict[str, str] = {}
    path = contact_path(settings)
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                stored = {key: _clean(payload.get(key)) for key in FIELDS
                          if _clean(payload.get(key))}
        except (OSError, json.JSONDecodeError):
            stored = {}
    if db is not None:
        for key, value in _from_preferences(db).items():
            stored.setdefault(key, value)
    if not stored.get("full_name") and (stored.get("first_name") or stored.get("last_name")):
        stored["full_name"] = " ".join(
            part for part in (stored.get("first_name"), stored.get("last_name")) if part)
    if stored.get("full_name") and not (stored.get("first_name") and stored.get("last_name")):
        first, last = split_name(stored["full_name"])
        stored.setdefault("first_name", first)
        stored.setdefault("last_name", last)
    return stored


def missing_contact(settings, db=None) -> list[str]:
    contact = load_contact(settings, db)
    return [field for field in REQUIRED if not contact.get(field)]


def save_contact(settings, payload: dict[str, Any]) -> Path:
    """Write the contact file with owner-only permissions and no echo."""
    data = {key: _clean(payload.get(key)) for key in FIELDS if _clean(payload.get(key))}
    if data.get("phone"):
        data["phone"] = normalise_phone(data["phone"])
    path = contact_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    return path


def contact_status(settings, db=None) -> dict[str, Any]:
    """Which fields are known — never the values themselves."""
    contact = load_contact(settings, db)
    return {
        "path": str(contact_path(settings)),
        "exists": contact_path(settings).is_file(),
        "fields": {field: bool(contact.get(field)) for field in FIELDS},
        "missing_required": missing_contact(settings, db),
    }

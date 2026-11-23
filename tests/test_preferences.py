"""Search preferences: parsing, validation, persistence and the CLI editor."""
from __future__ import annotations

import json

import pytest

from careerpilot.cli import main
from careerpilot.store import (
    candidate_preferences,
    normalise_locations,
    parse_location_label,
    save_search_preferences,
)


class TestLocationParsing:
    def test_indian_city_is_split_into_parts(self):
        record = parse_location_label("Indore, Madhya Pradesh, India")
        assert record["city"] == "Indore"
        assert record["region"] == "Madhya Pradesh"
        assert record["country"] == "India"
        assert record["remote"] is False

    def test_remote_is_flagged(self):
        assert parse_location_label("Remote")["remote"] is True

    def test_anywhere_in_india_keeps_country_only(self):
        record = parse_location_label("Anywhere in India")
        assert record["country"] == "India"
        assert record["city"] is None

    def test_unknown_country_is_not_assumed_to_be_india(self):
        assert parse_location_label("Berlin")["country"] is None


class TestNormaliseLocations:
    def test_priority_follows_order_and_duplicates_are_dropped(self):
        rows = normalise_locations("Indore, Madhya Pradesh, India\nRemote\nremote\n")
        assert [row["label"] for row in rows] == ["Indore, Madhya Pradesh, India", "Remote"]
        assert [row["priority"] for row in rows] == [1, 2]

    def test_existing_details_are_preserved_with_new_priority(self):
        existing = [{"label": "Pune, Maharashtra, India", "city": "Pune",
                     "region": "Maharashtra", "country": "India", "priority": 7}]
        rows = normalise_locations("Pune, Maharashtra, India", existing)
        assert rows[0]["region"] == "Maharashtra"
        assert rows[0]["priority"] == 1


class TestSavePreferences:
    def test_valid_payload_is_persisted(self, db):
        prefs = save_search_preferences(db, {
            "locations": "Indore, Madhya Pradesh, India\nRemote",
            "roles": "SOC Analyst L1\nVAPT Engineer",
            "work_modes": ["remote", "hybrid"],
            "experience": {"primary_max_years": 1, "secondary_min_years": 1,
                           "secondary_max_years": 3, "include_secondary": True},
            "freshness_days": 30,
        })
        assert prefs["roles"] == ["SOC Analyst L1", "VAPT Engineer"]
        assert prefs["work_modes"] == ["remote", "hybrid"]
        assert prefs["freshness_days"] == 30
        stored = candidate_preferences(db)
        assert stored["freshness_days"] == 30
        assert stored["locations"][1]["label"] == "Remote"

    def test_partial_payload_keeps_untouched_fields(self, db):
        before = candidate_preferences(db)
        after = save_search_preferences(db, {"freshness_days": 14})
        assert after["freshness_days"] == 14
        assert after["roles"] == before["roles"]
        assert after["locations"] == before["locations"]

    @pytest.mark.parametrize("payload, message", [
        ({"locations": "   \n  "}, "At least one search location"),
        ({"roles": " \n"}, "At least one target role"),
        ({"work_modes": ["mars"]}, "Unknown work mode"),
        ({"work_modes": []}, "Select at least one work mode"),
        ({"freshness_days": 0}, "between 1 and 365"),
        ({"freshness_days": "soon"}, "whole number of days"),
        ({"experience": {"primary_max_years": -1}}, "between 0 and 50"),
        ({"experience": {"secondary_min_years": 9, "secondary_max_years": 3}},
         "cannot exceed its maximum"),
    ])
    def test_invalid_payload_is_rejected(self, db, payload, message):
        with pytest.raises(ValueError) as excinfo:
            save_search_preferences(db, payload)
        assert message in str(excinfo.value)

    def test_include_secondary_accepts_form_strings(self, db):
        prefs = save_search_preferences(db, {"experience": {"include_secondary": "on"}})
        assert prefs["experience"]["include_secondary"] is True
        prefs = save_search_preferences(db, {"experience": {"include_secondary": ""}})
        assert prefs["experience"]["include_secondary"] is False


class TestPreferencesCli:
    def test_show_prints_current_preferences(self, db, capsys):
        assert main(["preferences", "show"]) == 0
        out = capsys.readouterr().out
        assert "Locations:" in out
        assert "Indore" in out

    def test_show_json(self, db, capsys):
        assert main(["preferences", "show", "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["freshness_days"] == 60

    def test_edit_from_json_file(self, db, tmp_path, capsys):
        path = tmp_path / "prefs.json"
        path.write_text(json.dumps({"roles": ["Security Analyst"], "freshness_days": 14}), encoding="utf-8")
        assert main(["preferences", "edit", "--file", str(path)]) == 0
        stored = candidate_preferences(db)
        assert stored["roles"] == ["Security Analyst"]
        assert stored["freshness_days"] == 14

    def test_edit_rejects_invalid_json(self, db, tmp_path, capsys):
        path = tmp_path / "prefs.json"
        path.write_text("not json", encoding="utf-8")
        assert main(["preferences", "edit", "--file", str(path)]) == 1
        assert "not valid JSON" in capsys.readouterr().err

    def test_edit_rejects_missing_file(self, db, tmp_path, capsys):
        assert main(["preferences", "edit", "--file", str(tmp_path / "absent.json")]) == 1
        assert "not found" in capsys.readouterr().err


class TestFocusPersistence:
    def test_default_focus_is_seeded(self, db, settings):
        focus = candidate_preferences(db).get("focus") or {}
        assert focus["families"] == ["offsec", "ai_security"]
        assert "vapt" in focus["keywords"]

    def test_focus_survives_an_unrelated_preference_edit(self, db):
        current = candidate_preferences(db)
        updated = save_search_preferences(db, {
            "locations": current["locations"],
            "roles": current["roles"] + ["Junior Penetration Tester"],
        })
        assert updated["focus"]["families"] == ["offsec", "ai_security"]

    def test_focus_can_be_changed(self, db):
        current = candidate_preferences(db)
        updated = save_search_preferences(db, {
            "locations": current["locations"],
            "roles": current["roles"],
            "focus": {"label": "Meri focus", "families": ["offsec"],
                      "keywords": ["vapt", "junior pentest"]},
        })
        assert updated["focus"]["label"] == "Meri focus"
        assert updated["focus"]["keywords"] == ["vapt", "junior pentest"]

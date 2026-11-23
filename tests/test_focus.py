"""Primary focus roles: junior penetration testing, VAPT and AI security."""
from __future__ import annotations

from careerpilot.focus import (
    DEFAULT_LABEL,
    focus_config,
    focus_rank,
    is_entry_level,
    is_focus_title,
)


class TestFocusConfig:
    def test_default_comes_from_settings(self, settings):
        config = focus_config(settings)
        assert config["families"] == ["offsec", "ai_security"]
        assert "vapt" in config["keywords"]

    def test_saved_preferences_win_over_settings(self, settings):
        prefs = {"focus": {"label": "Meri priority", "families": ["offsec"],
                           "keywords": ["vapt"]}}
        config = focus_config(settings, prefs)
        assert config["label"] == "Meri priority"
        assert config["families"] == ["offsec"]

    def test_empty_saved_focus_falls_back_to_the_default(self, settings):
        assert focus_config(settings, {"focus": {}})["families"] == ["offsec", "ai_security"]

    def test_missing_focus_still_has_a_label(self, settings):
        settings.settings["search"].pop("focus", None)
        config = focus_config(settings, {})
        assert config["label"] == DEFAULT_LABEL
        assert config["keywords"]


class TestFocusTitles:
    def test_primary_targets_match(self, settings):
        for title in ("VAPT", "VAPT Intern", "Junior Penetration Tester",
                      "Penetration Testing Intern", "AI Security Intern",
                      "LLM Security Research Intern", "AI Red Team Engineer",
                      "Vulnerability Assessment and Pen-testing Intern"):
            assert is_focus_title(title, settings), title

    def test_other_security_roles_are_not_primary(self, settings):
        for title in ("SOC Analyst L1", "Network Security Engineer",
                      "Security Analyst", "IT Support Engineer"):
            assert not is_focus_title(title, settings), title

    def test_focus_rank_orders_primary_first(self, settings):
        assert focus_rank("VAPT Intern", settings) == 0
        assert focus_rank("SOC Analyst", settings) == 1

    def test_entry_level_words(self):
        assert is_entry_level("VAPT Intern")
        assert is_entry_level("Junior Penetration Tester")
        assert is_entry_level("Graduate Trainee Security")
        assert not is_entry_level("Senior Penetration Tester")

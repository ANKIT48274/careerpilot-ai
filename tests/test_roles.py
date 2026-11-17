"""India-first role taxonomy: coverage, classification and evidence gates."""
from __future__ import annotations

import json
from pathlib import Path

from careerpilot import roles

CONFIG = Path(__file__).resolve().parent.parent / "config" / "roles.yaml"


class TestTaxonomy:
    def test_every_family_has_titles(self, settings):
        table = roles.families(settings)
        assert len(table) == 7
        for family_id, data in table.items():
            assert data.get("titles"), family_id

    def test_settings_role_list_matches_taxonomy(self, settings):
        configured = settings.get("search.roles", [])
        taxonomy = roles.all_titles(settings)
        missing = [title for title in taxonomy if title not in configured]
        assert missing == []

    def test_yaml_loads(self):
        import yaml

        data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
        assert "families" in data


class TestClassification:
    def test_vapt_intern(self, settings):
        assert roles.classify_title("VAPT Intern", settings) == "offsec"

    def test_longest_title_wins(self, settings):
        assert roles.classify_title("Junior VAPT Engineer", settings) == "offsec"

    def test_web_api(self, settings):
        assert roles.classify_title("Application Security Intern", settings) == "web_api"

    def test_network_security(self, settings):
        assert roles.classify_title("Network Security Engineer Intern", settings) == "network_security"

    def test_ai_security(self, settings):
        assert roles.classify_title("AI Red Team Engineer", settings) == "ai_security"

    def test_soc_l1(self, settings):
        assert roles.classify_title("SOC Analyst L1", settings) == "soc"

    def test_it_infrastructure(self, settings):
        assert roles.classify_title("Junior System Administrator", settings) == "it_infra"

    def test_system_on_chip_is_not_a_soc_role(self, settings):
        assert roles.classify_title("SoC Design Engineer", settings) is None

    def test_unrelated_title(self, settings):
        assert roles.classify_title("Mechanical Design Engineer", settings) is None

    def test_classification_without_settings_uses_default(self):
        assert roles.classify_title("VAPT Intern") == "offsec"


class TestEvidenceGates:
    def test_soc_needs_siem_evidence(self, settings):
        gaps = roles.evidence_gaps(settings, "soc", {"skills": ["Python", "Linux"]})
        assert "SIEM" in gaps

    def test_soc_evidence_satisfied(self, settings):
        gaps = roles.evidence_gaps(settings, "soc",
                                   {"skills": ["SIEM", "alert triage", "log analysis"],
                                    "projects": [{"title": "incident analysis lab"}]})
        assert gaps == []

    def test_offsec_has_no_gate(self, settings):
        assert roles.evidence_requirements(settings, "offsec") == []

    def test_missing_family_has_no_requirements(self, settings):
        assert roles.evidence_requirements(settings, "does-not-exist") == []


class TestCoverage:
    def test_coverage_counts(self, settings):
        summary = roles.coverage(settings)
        assert summary["families"] == 7
        assert summary["titles"] >= 50
        assert set(summary["evidence_gates"]) == {"soc", "it_infra"}

    def test_merge_keeps_existing_order_and_adds_new(self, settings):
        merged = roles.merge_into(["My custom role"], settings)
        assert merged[0] == "My custom role"
        assert "VAPT Intern" in merged
        assert len(merged) == len(set(merged))

    def test_titles_with_family_json_safe(self, settings):
        rows = roles.titles_with_family(settings)
        assert json.dumps(rows)
        assert {"title", "family", "family_name"} <= set(rows[0])

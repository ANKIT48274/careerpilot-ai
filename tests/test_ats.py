"""ATS auto-apply: provider detection, truthful answers, gates and recording."""
from __future__ import annotations

from datetime import date

import pytest

from careerpilot import ats
from careerpilot.ats_browser import (
    DEFAULT_PROVIDERS,
    FormOutcome,
    SUPPORTED,
    answer_for,
    apply_url,
    detect_provider,
)
from careerpilot.contact import save_contact
from careerpilot.db import now_iso
from careerpilot.gmail.verify_code import extract_code
from careerpilot.normalize import normalize_job
from careerpilot.store import store_job


class TestProviderDetection:
    def test_greenhouse_job_board(self):
        assert detect_provider("https://job-boards.greenhouse.io/cloudsek/jobs/6115382004") == "greenhouse"
        assert detect_provider("https://boards.greenhouse.io/acme/jobs/1") == "greenhouse"

    def test_lever_and_ashby(self):
        assert detect_provider("https://jobs.lever.co/cred/abc/apply") == "lever"
        assert detect_provider("https://jobs.ashbyhq.com/openai/123") == "ashby"

    def test_portals_that_need_a_login_are_not_forms(self):
        for url in ("https://www.naukri.com/jd/job-listings-x",
                    "https://www.linkedin.com/jobs/view/4459817131",
                    "https://in.indeed.com/viewjob?jk=4b68e0ef4950873b",
                    "https://www.rubrik.com/company/careers/job.8366954?gh_jid=8366954"):
            assert detect_provider(url) is None, url

    def test_smartrecruiters_form_lives_behind_oga(self):
        url = "https://jobs.smartrecruiters.com/Eurofins/744000163136698-x"
        assert apply_url(url) == url + "?oga=true"
        oneclick = "https://jobs.smartrecruiters.com/oneclick-ui/company/Eurofins/publication/abc"
        assert apply_url(oneclick) == oneclick
        assert "smartrecruiters" not in DEFAULT_PROVIDERS

    def test_workable_and_smartrecruiters_are_public_forms(self):
        assert detect_provider("https://jobs.workable.com/view/nX7K9MKYDsP54QABqEQa9f/job") == "workable"
        assert detect_provider("https://apply.workable.com/breachlock/j/nX7K9MKYDsP54QABqEQa9f/") == "workable"
        assert detect_provider("https://jobs.smartrecruiters.com/Eurofins/744000163136698-x") == "smartrecruiters"

    def test_lever_form_url_is_the_apply_page(self):
        url = "https://jobs.lever.co/cred/abc"
        assert apply_url(url) == "https://jobs.lever.co/cred/abc/apply"
        assert apply_url("https://jobs.lever.co/cred/abc/apply") == "https://jobs.lever.co/cred/abc/apply"


class TestTruthfulAnswers:
    contact = {
        "first_name": "Test", "last_name": "Candidate", "full_name": "Test Candidate",
        "email": "test@example.com", "phone": "+911234567890", "country": "India",
        "city": "Indore", "linkedin": "https://www.linkedin.com/in/test",
    }
    answers = {"current_ctc": "1.5 lakh"}

    def test_standard_fields(self):
        assert answer_for("First Name*", self.contact, self.answers) == "Test"
        assert answer_for("Last name", self.contact, self.answers) == "Candidate"
        assert answer_for("Email*", self.contact, self.answers) == "test@example.com"
        assert answer_for("Phone*", self.contact, self.answers) == "+911234567890"

    def test_questions_from_saved_answers(self):
        assert answer_for("What's your current CTC?*", self.contact, self.answers) == "1.5 lakh"
        assert answer_for("LinkedIn Profile", self.contact, self.answers).endswith("/test")

    def test_unknown_question_is_not_invented(self):
        assert answer_for("Total years of experience in cybersecurity*", self.contact, self.answers) is None
        assert answer_for("Expected CTC", self.contact, self.answers) is None

    def test_optional_by_design_questions_are_left_blank(self):
        from careerpilot.ats_browser import is_optional_by_design

        assert is_optional_by_design("Gender")
        assert is_optional_by_design("Veteran status")
        assert not is_optional_by_design("First Name*")


class TestVerificationCode:
    def test_greenhouse_h1_code(self):
        body = ("<p>Copy and paste this code into the security code field:</p>"
                "<h1>AB12CD34</h1><p>After you enter the code, resubmit.</p>")
        assert extract_code(body) == "AB12CD34"

    def test_code_next_to_the_words(self):
        assert extract_code("Your security code is 99887766") == "99887766"

    def test_no_code_in_an_ordinary_email(self):
        assert extract_code("Thanks for applying to Acme. We will be in touch.") is None


class TestConfig:
    def test_defaults_are_conservative(self):
        config = ats.DEFAULT_CONFIG
        assert config["submit"] is False
        # Only boards whose form has been driven end to end are on by default.
        assert config["providers"] == list(DEFAULT_PROVIDERS)
        assert set(config["providers"]) <= set(SUPPORTED)

    def test_settings_override(self, settings):
        settings.settings["apply"]["ats"] = {"submit": True, "daily_limit": 4,
                                             "providers": ["greenhouse"]}
        config = ats.ats_config(settings)
        assert config["submit"] is True
        assert config["daily_limit"] == 4
        assert config["providers"] == ["greenhouse"]

    def test_unknown_provider_is_dropped(self, settings):
        settings.settings["apply"]["ats"] = {"providers": ["greenhouse", "naukri"]}
        assert ats.ats_config(settings)["providers"] == ["greenhouse"]


def _ready_environment(db, settings, make_job, tmp_path, **overrides):
    save_contact(settings, {"first_name": "Test", "last_name": "Candidate",
                            "full_name": "Test Candidate", "email": "test@example.com",
                            "phone": "+911234567890"})
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 test")
    apply_cfg = settings.settings.setdefault("apply", {})
    apply_cfg["resume_fallback"] = str(resume)
    apply_cfg["tailored_resume_required"] = False
    payload = dict(
        title="VAPT Intern", company_name="Acme Security",
        description="Python, Linux, Burp Suite and web application testing.",
        source_url="https://job-boards.greenhouse.io/acme/jobs/1",
        official_url="https://job-boards.greenhouse.io/acme/jobs/1",
        application_url="https://job-boards.greenhouse.io/acme/jobs/1",
    )
    payload.update(overrides)
    url = payload["application_url"]
    payload.setdefault("official_url", url)
    payload["official_url"] = overrides.get("official_url", url)
    stored = store_job(db, normalize_job(make_job(**payload)))
    return stored["job_id"], resume


def _score(db, job_id, score):
    db.execute(
        "INSERT INTO job_match(job_id, profile_revision, score, verdict, created_at) "
        "VALUES (?,?,?,?,?)", (job_id, "rev-test", score, "consider", "2026-11-23T10:00:00+05:30"))


class TestGates:
    def test_focus_job_above_the_lower_floor_is_eligible(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(db, settings, make_job, tmp_path)
        _score(db, job_id, 50)
        decision = ats.evaluate(db, settings, job_id)
        assert decision["eligible"], decision["blocking_failures"]

    def test_non_focus_job_needs_the_full_score(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(db, settings, make_job, tmp_path,
                                       title="SOC Analyst L1")
        _score(db, job_id, 50)
        decision = ats.evaluate(db, settings, job_id)
        assert "match_score" in decision["blocking_failures"]

    def test_naukri_posting_is_not_an_ats_form(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(
            db, settings, make_job, tmp_path,
            application_url="https://www.naukri.com/jd/job-listings-vapt")
        _score(db, job_id, 70)
        decision = ats.evaluate(db, settings, job_id)
        assert "form_provider" in decision["blocking_failures"]

    def test_missing_contact_blocks(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(db, settings, make_job, tmp_path)
        _score(db, job_id, 70)
        settings.data_dir.joinpath("secrets", "contact.json").unlink()
        db.execute("UPDATE preference SET value_json = '{}' WHERE key = 'gmail'")
        decision = ats.evaluate(db, settings, job_id)
        assert "contact" in decision["blocking_failures"]

    def test_already_applied_blocks_a_second_submission(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(db, settings, make_job, tmp_path)
        _score(db, job_id, 70)
        ats.record_submitted(db, settings, job_id, provider="greenhouse",
                             confirmation="Track your application")
        decision = ats.evaluate(db, settings, job_id)
        assert "duplicate_application" in decision["blocking_failures"]

    def test_daily_limit_blocks(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(db, settings, make_job, tmp_path)
        _score(db, job_id, 70)
        for index in range(2):
            db.execute(
                "INSERT INTO ats_attempt(id, job_id, provider, url, status, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (f"ats_test{index}", job_id, "greenhouse", "https://x", "submitted",
                 f"{date.today().isoformat()}T09:0{index}:00+05:30",
                 f"{date.today().isoformat()}T09:0{index}:00+05:30"))
        settings.settings["apply"]["ats"] = {"daily_limit": 2}
        decision = ats.evaluate(db, settings, job_id)
        assert "daily_limit" in decision["blocking_failures"]


class TestRecording:
    def test_confirmed_submission_is_recorded_as_applied(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(db, settings, make_job, tmp_path)
        result = ats.record_submitted(db, settings, job_id, provider="greenhouse",
                                      confirmation="Track your application")
        app = dict(db.one("SELECT * FROM application WHERE id = ?", (result["application_id"],)))
        assert app["status"] == "APPLIED"
        assert app["applied_on"] == date.today().isoformat()
        assert app["application_route"] == "ats"
        assert app["submission_confirmation"].startswith("ats:greenhouse:")

    def test_recording_requires_evidence(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(db, settings, make_job, tmp_path)
        with pytest.raises(ValueError):
            ats.record_submitted(db, settings, job_id, provider="greenhouse", confirmation="")

    def test_pending_dedupes_and_skips_applied_jobs(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(db, settings, make_job, tmp_path)
        for index in range(2):
            db.execute(
                "INSERT INTO ats_attempt(id, job_id, provider, url, status, reason, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (f"ats_p{index}", job_id, "greenhouse", "https://x", "blocked",
                 "form wants an answer the candidate has not supplied: years",
                 now_iso(), now_iso()))
        assert len(ats.pending(db)) == 1
        ats.record_submitted(db, settings, job_id, provider="greenhouse", confirmation="ok")
        assert ats.pending(db) == []

    def test_closed_attempt_is_not_pending(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(db, settings, make_job, tmp_path)
        db.execute("UPDATE job SET status = 'closed' WHERE id = ?", (job_id,))
        db.execute(
            "INSERT INTO ats_attempt(id, job_id, provider, url, status, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            ("ats_closed", job_id, "greenhouse", "https://x", "blocked",
             now_iso(), now_iso()))
        assert ats.pending(db) == []


class TestBrowserHelpers:
    """Real DOM checks for the generic question filler."""

    @pytest.fixture()
    def page(self):
        sync_api = pytest.importorskip("playwright.sync_api")
        with sync_api.sync_playwright() as manager:
            try:
                browser = manager.chromium.launch(channel="chrome", headless=True)
            except Exception:  # noqa: BLE001 - no Chrome in this environment
                pytest.skip("Chrome is not available for the DOM test")
            page = browser.new_page()
            yield page
            browser.close()

    def test_known_question_is_filled_and_unknown_required_stops(self, page):
        from careerpilot.ats_browser import _fill_custom_questions

        page.set_content("""
            <form>
              <label for="ctc">What's your current CTC?*</label>
              <input id="ctc" required>
              <label for="years">Total years of experience*</label>
              <input id="years" required>
              <label for="why">Why do you want this role?</label>
              <textarea id="why"></textarea>
            </form>""")
        outcome = FormOutcome(provider="greenhouse", url="x", status="filled")
        _fill_custom_questions(page, {"full_name": "Test Candidate"}, {"current_ctc": "1.5 lakh"}, outcome)
        assert page.input_value("#ctc") == "1.5 lakh"
        assert any("years of experience" in item.lower() for item in outcome.unanswered)
        assert page.input_value("#why") == ""

    def test_group_question_comes_from_the_heading_not_the_option(self, page):
        from careerpilot.ats_browser import _groups

        page.set_content("""
            <div class="field">
              <div class="label">* Do you have any of the following certifications?</div>
              <div class="group">
                <label class="item"><input type="checkbox" name="certs" value="OSCP"> OSCP</label>
                <label class="item"><input type="checkbox" name="certs" value="CRTP"> CRTP</label>
              </div>
            </div>""")
        groups = _groups(page, "checkbox")
        assert len(groups) == 1
        assert "Do you have any of the following certifications?" in groups[0]["question"]
        assert [option["text"] for option in groups[0]["options"]] == ["OSCP", "CRTP"]

    def test_equal_opportunity_question_is_declined_not_answered(self, page):
        from careerpilot.ats_browser import _handle_groups

        page.set_content("""
            <fieldset>
              <legend>Gender</legend>
              <label><input type="radio" name="gender" value="m"> Male</label>
              <label><input type="radio" name="gender" value="d"> Decline to answer</label>
            </fieldset>""")
        outcome = FormOutcome(provider="workable", url="x", status="filled")
        _handle_groups(page, outcome)
        assert page.is_checked('input[value="d"]')
        assert not page.is_checked('input[value="m"]')


class TestAddressAnswers:
    def test_address_falls_back_to_a_real_place_never_a_street(self):
        contact = {"city": "Indore", "state": "Madhya Pradesh", "country": "India"}
        assert answer_for("Address*", contact, {}) == "Indore, India"
        assert answer_for("Street address", {"address": "12 Real Road"}, {}) == "12 Real Road"

    def test_unanswered_question_returns_nothing(self):
        assert answer_for("Total years of experience in cybersecurity", {}, {}) is None
        assert answer_for("Expected CTC", {}, {"expected_ctc": "1.5 lakh"}) == "1.5 lakh"

    def test_workable_style_wording_is_understood(self):
        answers = {"expected_ctc": "1.5 lakh", "current_ctc": "1.5 lakh"}
        assert answer_for("Please mention your expected annual CTC (LPA)", {}, answers) == "1.5 lakh"
        assert answer_for("What is your Current CTC (LPA)?", {}, answers) == "1.5 lakh"
        assert answer_for("Please mention your current notice period.", {}, {}) is None

    def test_poc_ownership_question_maps_to_the_saved_answer(self):
        label = "Have you independently managed cybersecurity POCs end-to-end?*"
        assert answer_for(label, {}, {"managed_pocs": "Yes"}) == "Yes"
        assert answer_for(label, {}, {}) is None

    def test_country_is_never_guessed(self):
        assert answer_for("Country", {}, {}) is None


class TestWorkableConnector:
    def test_job_maps_to_a_discovered_job(self):
        from careerpilot.connectors.workable import job_to_discovered

        raw = {
            "id": "abc", "title": "Penetration Tester (AEV)",
            "url": "https://jobs.workable.com/view/abc/penetration-tester",
            "description": "<p>Test web apps.</p>", "requirementsSection": "",
            "department": "Security", "employmentType": "Full-time",
            "created": "2026-11-20T08:00:00.000Z", "workplace": "hybrid",
            "company": {"id": "c1", "title": "BreachLock"},
            "location": {"city": "Pune", "subregion": "Maharashtra", "countryName": "India"},
        }
        job = job_to_discovered(raw)
        assert job.company_name == "BreachLock"
        assert job.title == "Penetration Tester (AEV)"
        assert job.application_url == raw["url"]
        assert job.location == "Pune, Maharashtra, India (hybrid)"
        assert job.published_date == "2026-11-20"
        assert "<p>" not in job.description

    def test_page_size_stays_within_the_api_limit(self):
        from careerpilot.connectors.workable import WorkableConnector

        assert WorkableConnector.PAGE_SIZE <= 20

CERTS = [
    "HTB Certified Offensive AI Expert (COAE)",
    "Certified Cybersecurity Foundations (Hackviser)",
    "Certified Red Team Operations Management (CRTOM)",
    "Web Application Penetration Tester (AIWAPT)",
]


class TestCertificationAnswers:
    """Only certifications the candidate really holds are ever ticked."""

    def test_acronym_matches_its_full_certification(self):
        from careerpilot.ats_browser import certification_matches

        assert certification_matches("COAE", CERTS)
        assert certification_matches("CRTOM", CERTS)

    def test_full_name_matches(self):
        from careerpilot.ats_browser import certification_matches

        assert certification_matches("HTB Certified Offensive AI Expert (COAE)", CERTS)

    def test_a_certificate_not_held_is_never_ticked(self):
        from careerpilot.ats_browser import certification_matches

        assert certification_matches("OSCP", CERTS) is False
        assert certification_matches("OSCP / OSWE", CERTS) is False
        assert certification_matches("CRTP", CERTS) is False

    def test_a_generic_word_does_not_match(self):
        from careerpilot.ats_browser import certification_matches

        assert certification_matches("Security", CERTS) is False
        assert certification_matches("Certified", CERTS) is False

    def test_two_words_from_the_name_are_enough(self):
        from careerpilot.ats_browser import certification_matches

        assert certification_matches("Offensive AI", CERTS)
        assert certification_matches("Penetration Tester", CERTS)

    def test_no_configured_certifications_ticks_nothing(self):
        from careerpilot.ats_browser import certification_matches

        assert certification_matches("COAE", []) is False

    def test_the_list_comes_from_settings(self, settings):
        from careerpilot.apply import certifications

        settings.settings["apply"]["certifications"] = CERTS
        assert certifications(settings) == CERTS

    def test_a_comma_separated_string_still_works(self, settings):
        from careerpilot.apply import certifications

        settings.settings["apply"]["certifications"] = "COAE, CRTOM"
        assert certifications(settings) == ["COAE", "CRTOM"]

    def test_missing_setting_means_no_claims(self, settings):
        from careerpilot.apply import certifications

        settings.settings.get("apply", {}).pop("certifications", None)
        assert certifications(settings) == []


class TestDailyLimitCanBeRemoved:
    def test_zero_means_no_cap(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(db, settings, make_job, tmp_path)
        _score(db, job_id, 70)
        for index in range(5):
            db.execute(
                "INSERT INTO ats_attempt(id, job_id, provider, url, status, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (f"ats_zero{index}", job_id, "greenhouse", "https://x", "submitted",
                 f"{date.today().isoformat()}T09:0{index}:00+05:30",
                 f"{date.today().isoformat()}T09:0{index}:00+05:30"))
        settings.settings["apply"]["ats"] = {"daily_limit": 0}
        decision = ats.evaluate(db, settings, job_id)
        assert "daily_limit" not in decision["blocking_failures"]

    def test_the_score_floor_still_blocks_without_a_cap(self, db, settings, make_job, tmp_path):
        job_id, _ = _ready_environment(db, settings, make_job, tmp_path)
        _score(db, job_id, 10)
        settings.settings["apply"]["ats"] = {"daily_limit": 0}
        decision = ats.evaluate(db, settings, job_id)
        assert decision["eligible"] is False
        assert "match_score" in decision["blocking_failures"]


class TestCertificationCheckboxDom:
    """Real DOM: the certification group ticks only the held certificates."""

    @pytest.fixture()
    def browser_page(self):
        sync_api = pytest.importorskip("playwright.sync_api")
        with sync_api.sync_playwright() as manager:
            try:
                browser = manager.chromium.launch(channel="chrome", headless=True)
            except Exception:  # noqa: BLE001 - no Chrome in this environment
                pytest.skip("Chrome is not available for the DOM test")
            page = browser.new_page()
            yield page
            browser.close()

    def test_held_certificates_are_ticked_and_others_are_not(self, browser_page):
        from careerpilot.ats_browser import _handle_groups

        browser_page.set_content("""
            <form>
              <div class="field">
                <div class="label">* Do you have any of the following certifications?</div>
                <div class="group">
                  <label><input type="checkbox" name="certs" value="coae"> COAE</label>
                  <label><input type="checkbox" name="certs" value="oscp"> OSCP</label>
                  <label><input type="checkbox" name="certs" value="crtom"> CRTOM</label>
                </div>
              </div>
            </form>""")
        outcome = FormOutcome(provider="workable", url="x", status="filled")
        _handle_groups(browser_page, outcome, certifications=CERTS)
        assert browser_page.is_checked('input[value="coae"]') is True
        assert browser_page.is_checked('input[value="crtom"]') is True
        assert browser_page.is_checked('input[value="oscp"]') is False
        assert outcome.unanswered == []

    def test_a_group_with_no_match_is_left_for_the_candidate(self, browser_page):
        from careerpilot.ats_browser import _handle_groups

        browser_page.set_content("""
            <form>
              <div class="field">
                <div class="label">* Which certifications do you hold?</div>
                <div class="group">
                  <label><input type="checkbox" name="certs" value="oscp"> OSCP</label>
                  <label><input type="checkbox" name="certs" value="cissp"> CISSP</label>
                </div>
              </div>
            </form>""")
        outcome = FormOutcome(provider="workable", url="x", status="filled")
        _handle_groups(browser_page, outcome, certifications=CERTS)
        assert browser_page.is_checked('input[value="oscp"]') is False
        assert browser_page.is_checked('input[value="cissp"]') is False
        assert outcome.filled == []

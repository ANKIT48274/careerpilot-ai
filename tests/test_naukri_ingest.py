"""Naukri alert ingestion: portal card fields, URL retention and duplicates."""
from __future__ import annotations

from careerpilot.gmail.alert_parse import (
    detect_portal,
    listing_to_discovered,
    parse_listings,
)
from careerpilot.normalize import normalize_job
from careerpilot.store import store_job

# Real Naukri alert shape: the title sits above the posting link, the company
# and location sit below it, and the link is repeated at the end of the card.
NAUKRI_ALERT = """\
Naukri.com
Your job alert for Cyber Security
2 new jobs matching your profile

Cyber Security Analyst
https://www.naukri.com/job-listings-cyber-security-analyst-abc-technologies-mumbai-2-5-years-181126500123
ABC Technologies Pvt Ltd
https://www.ambitionbox.com/reviews/abc-technologies-reviews
4.1
https://www.ambitionbox.com/reviews/abc-technologies-reviews
Mumbai, Maharashtra
Experience: 1-3 Yrs
Salary: Rs 3-5 Lacs PA
Posted: 2 days ago
https://www.naukri.com/job-listings-cyber-security-analyst-abc-technologies-mumbai-2-5-years-181126500123?xp=2

VAPT Intern
https://www.naukri.com/job-listings-vapt-intern-xyz-security-noida-0-1-years-181126500456
XYZ Security Services
Noida, Uttar Pradesh
Salary: Not disclosed
Posted: today
https://www.naukri.com/job-listings-vapt-intern-xyz-security-noida-0-1-years-181126500456?xp=3
"""


def _listing(title: str) -> dict:
    listings = parse_listings(NAUKRI_ALERT, known_locations=["Mumbai", "Noida"])
    match = [item for item in listings if item["title"] == title]
    assert match, [item["title"] for item in listings]
    return match[0]


class TestNaukriParsing:
    def test_portal_detected(self):
        assert detect_portal("https://www.naukri.com/job-listings-x-181126500123") == "naukri"

    def test_two_listings_with_facts(self):
        listings = parse_listings(NAUKRI_ALERT, known_locations=["Mumbai", "Noida"])
        titles = {item["title"] for item in listings}
        assert titles == {"Cyber Security Analyst", "VAPT Intern"}

    def test_repeated_card_link_is_deduped(self):
        # Every card repeats its link with a different ``xp`` tracking param.
        listings = parse_listings(NAUKRI_ALERT, known_locations=["Mumbai", "Noida"])
        refs = [item["job_ref"] for item in listings]
        assert refs.count("181126500123") == 1

    def test_metadata_extracted(self):
        listing = _listing("Cyber Security Analyst")
        assert listing["company"] == "ABC Technologies Pvt Ltd"
        assert listing["location"] == "Mumbai, Maharashtra"
        assert listing["experience_text"] == "1-3 Yrs"
        assert "3-5" in listing["salary_text"]
        assert listing["posted_label"] == "2 days ago"
        assert listing["published_date"]
        assert listing["job_ref"] == "181126500123"

    def test_url_retained(self):
        listing = _listing("VAPT Intern")
        assert listing["url"] == (
            "https://www.naukri.com/job-listings-vapt-intern-xyz-security-"
            "noida-0-1-years-181126500456"
        )

    def test_not_disclosed_salary_stays_text(self):
        listing = _listing("VAPT Intern")
        assert listing["salary_text"] == "Not disclosed"

    def test_title_without_security_keyword(self):
        text = (
            "Naukri.com\n\n"
            "Computer Operator and Programming Assistant\n"
            "https://www.naukri.com/job-listings-computer-operator-excel-process-"
            "pardi-0-to-2-years-151026505152\n"
            "Excel Process\n"
            "Pardi\n"
        )
        listings = parse_listings(text)
        assert len(listings) == 1
        assert listings[0]["title"] == "Computer Operator and Programming Assistant"
        assert listings[0]["company"] == "Excel Process"
        assert listings[0]["location"] == "Pardi"

    def test_truncated_company_drops_ellipsis(self):
        text = (
            "Naukri.com\n\n"
            "SOC Analyst\n"
            "https://www.naukri.com/job-listings-soc-analyst-godaddy-pune-"
            "191026503383\n"
            "Godaddy Operating C...\n"
            "Pune\n"
        )
        listing = parse_listings(text)[0]
        assert listing["company"] == "Godaddy Operating C"

    def test_ambitionbox_review_link_is_not_a_posting(self):
        listings = parse_listings(NAUKRI_ALERT, known_locations=["Mumbai", "Noida"])
        assert all("ambitionbox" not in item["url"] for item in listings)


class TestNaukriNormalisation:
    def test_discovered_fields(self):
        listing = _listing("Cyber Security Analyst")
        job = listing_to_discovered(listing, subject="Naukri alert", sender="info@naukri.com")
        assert job is not None
        assert job.source_platform == "naukri"
        assert job.source_url == listing["url"]
        assert job.application_url == listing["url"]
        assert job.source_job_ref == "181126500123"
        assert job.published_date
        assert job.extra["portal_requires_login"] is True

    def test_experience_and_salary_normalised(self):
        listing = _listing("Cyber Security Analyst")
        job = listing_to_discovered(listing)
        norm = normalize_job(job)
        assert norm.exp_min == 1.0 and norm.exp_max == 3.0
        assert norm.salary_min == 300000.0 and norm.salary_max == 500000.0
        assert norm.salary_currency == "INR"

    def test_description_stays_partial(self):
        listing = _listing("VAPT Intern")
        norm = normalize_job(listing_to_discovered(listing))
        assert "partial listing" in norm.description.lower()

    def test_duplicate_store(self, db):
        listing = _listing("Cyber Security Analyst")
        job = normalize_job(listing_to_discovered(listing))
        first = store_job(db, job)
        second = store_job(db, normalize_job(listing_to_discovered(listing)))
        assert first["action"] == "new"
        assert second["action"] == "duplicate"
        assert second["job_id"] == first["job_id"]


class TestNaukriReparse:
    ALERT = """\
Naukri.com

AI Security Engineer Trainee
https://www.naukri.com/jd/job-listings-ai-security-engineer-trainee-vxu-consulting-hyderabad-0-to-7-years-281026033478
VXU Global Consulting
4.2
Hyderabad, Telangana
"""

    def _job(self):
        listing = parse_listings(self.ALERT, known_locations=["Hyderabad"])[0]
        return normalize_job(listing_to_discovered(listing))

    def test_experience_range_comes_from_the_posting_url(self):
        job = self._job()
        assert job.exp_min == 0.0 and job.exp_max == 7.0
        assert job.raw["experience_text"] == "0 to 7 years"

    def test_reimport_refreshes_a_stored_alert_stub(self, db):
        first = store_job(db, self._job())
        # Simulate an older parse that stored the stub without experience.
        db.execute("UPDATE job SET exp_min = NULL, exp_max = NULL WHERE id = ?", (first["job_id"],))
        second = store_job(db, self._job())
        assert second["action"] == "duplicate"
        row = db.one("SELECT exp_min, exp_max FROM job WHERE id = ?", (first["job_id"],))
        assert row["exp_min"] == 0.0 and row["exp_max"] == 7.0
        audit = db.one("SELECT action FROM audit_event WHERE action = 'job.alert_refreshed'")
        assert audit is not None

    def test_refresh_never_overwrites_a_full_description(self, db):
        from careerpilot.store import update_job_details

        first = store_job(db, self._job())
        full = "Real posting text with responsibilities and requirements."
        update_job_details(db, first["job_id"], {"description": full})
        store_job(db, self._job())
        row = db.one("SELECT description FROM job WHERE id = ?", (first["job_id"],))
        assert row["description"] == full

"""LinkedIn guest search parsing: offline fixtures, no network."""
from __future__ import annotations

from careerpilot.connectors.linkedin_guest import (
    clean_job_url,
    job_id,
    parse_cards,
    parse_detail,
)

CARDS = """
<li>
  <div class="base-card base-search-card" data-entity-urn="urn:li:jobPosting:4483633479">
    <a class="base-card__full-link" href="https://in.linkedin.com/jobs/view/penetration-tester-at-soffit-4483633479?position=1&amp;refId=abc"></a>
    <div class="base-search-card__info">
      <h3 class="base-search-card__title">Penetration Tester</h3>
      <h4 class="base-search-card__subtitle"><a href="/company/soffit">Soffit Infrastructure</a></h4>
      <span class="job-search-card__location">Kochi, Kerala, India</span>
      <time class="job-search-card__listdate" datetime="2026-11-20">20 Nov 2026</time>
    </div>
  </div>
</li>
<li>
  <div class="base-card base-search-card" data-entity-urn="urn:li:jobPosting:4483633479">
    <a class="base-card__full-link" href="https://in.linkedin.com/jobs/view/penetration-tester-at-soffit-4483633479?position=2"></a>
    <h3 class="base-search-card__title">Penetration Tester</h3>
  </div>
</li>
<li>
  <div class="base-card"><a class="base-card__full-link" href=""></a></div>
</li>
"""

DETAIL = """
<h2 class="top-card-layout__title">Penetration Tester</h2>
<a class="topcard__org-name-link" href="https://soffit.example/careers?trk=abc">Soffit</a>
<div class="description__text">
  <div class="show-more-less-html__markup">
    <p>Perform web and network penetration tests.</p>
    <p>Send your resume to careers@soffit.example</p>
  </div>
</div>
<code id="applyUrl">https://soffit.example/apply/1</code>
"""


class TestParsing:
    def test_cards_are_parsed_and_deduplicated(self):
        cards = parse_cards(CARDS, keywords="penetration testing")
        assert len(cards) == 1
        card = cards[0]
        assert card["title"] == "Penetration Tester"
        assert card["company_name"] == "Soffit Infrastructure"
        assert card["location"] == "Kochi, Kerala, India"
        assert card["published_date"] == "2026-11-20"
        assert card["source_job_ref"] == "4483633479"
        assert "refId" not in card["source_url"]

    def test_empty_or_malformed_cards_are_skipped(self):
        assert parse_cards("<li></li><ul></ul>") == []

    def test_job_url_and_id_helpers(self):
        url = "https://in.linkedin.com/jobs/view/penetration-tester-at-soffit-4483633479?x=1"
        assert clean_job_url(url).endswith("4483633479")
        assert job_id(url) == "4483633479"
        assert job_id("https://in.linkedin.com/jobs/view/no-number") is None

    def test_detail_carries_the_description_and_apply_link(self):
        detail = parse_detail(DETAIL)
        assert "penetration tests" in detail["description"]
        assert "careers@soffit.example" in detail["description"]
        assert detail["apply_url"] == "https://soffit.example/apply/1"
        assert detail["company_url"] == "https://soffit.example/careers"
        assert detail["title"] == "Penetration Tester"

    def test_detail_without_markup_is_empty_not_an_error(self):
        detail = parse_detail("<html><body>sign in</body></html>")
        assert detail["description"] == ""
        assert detail["apply_url"] == ""

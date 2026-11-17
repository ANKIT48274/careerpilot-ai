"""Turn job-alert email bodies into job records.

Alert digests from Naukri, LinkedIn, Indeed and similar portals are *summaries*.
They show a title, a company, sometimes a location, and a link back to the
portal. This module records exactly what the email shows and nothing more.

Rules enforced here:

* The portal page is never fetched. These platforms require a login and their
  terms prohibit automated access, so the stored job keeps the portal URL as a
  manual apply route.
* A title and a company name must both be identifiable in the email text.
  Partial listings are reported back to the caller as ``skipped`` so they can be
  surfaced as a manual action instead of becoming invented jobs.
* Every imported job is marked unverified until the candidate opens the posting.
"""
from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import urlsplit

from ..models import DiscoveredJob
from ..textutil import html_to_text, sanitize_text

# Portal hosts that appear inside alert digests. These are *link patterns*, not
# fetch targets.
PORTAL_HOSTS: dict[str, tuple[str, str]] = {
    "naukri.com": ("naukri", "Naukri"),
    "linkedin.com": ("linkedin", "LinkedIn"),
    "indeed.com": ("indeed", "Indeed"),
    "indeed.co.in": ("indeed", "Indeed"),
    "foundit.in": ("foundit", "Foundit"),
    "monsterindia.com": ("foundit", "Foundit"),
    "instahyre.com": ("instahyre", "Instahyre"),
    "cutshort.io": ("cutshort", "Cutshort"),
    "hirist.com": ("hirist", "Hirist"),
    "hirist.tech": ("hirist", "Hirist"),
    "iimjobs.com": ("iimjobs", "iimjobs"),
    "timesjobs.com": ("timesjobs", "TimesJobs"),
    "freshersworld.com": ("freshersworld", "Freshersworld"),
    "apna.co": ("apna", "Apna"),
    "wellfound.com": ("wellfound", "Wellfound"),
    "glassdoor.co.in": ("glassdoor", "Glassdoor"),
    "glassdoor.com": ("glassdoor", "Glassdoor"),
}

# A link only counts as a job link when its path looks like a posting.
JOB_PATH_HINTS = (
    "/jobs/", "/job/", "/job-listings", "/viewjob", "/rc/clk", "/jobs/view/",
    "/internship/", "/internships/", "/j/", "/position/", "/vacancy/",
)

# Role words used to recognise a title line. Kept deliberately broad because
# employers do not follow a taxonomy, but still narrow enough to reject
# marketing copy and navigation lines.
ROLE_WORDS = (
    "cyber", "security", "vapt", "penetration", "pentest", "pentester", "soc",
    "red team", "blue team", "application security", "appsec", "network security",
    "information security", "infosec", "threat", "vulnerability", "malware",
    "forensic", "grc", "risk analyst", "security engineer", "security analyst",
    "security intern", "security consultant", "devsecops", "cloud security",
    "ai security", "llm security", "it support", "system administrator",
    "sysadmin", "network engineer", "network administrator", "helpdesk",
    "help desk", "infrastructure", "technical support", "security research",
)

NOISE_LINES = {
    "view job", "view jobs", "apply now", "easy apply", "easily apply", "apply",
    "see more", "see all", "new", "recommended for you", "jobs for you",
    "unsubscribe", "manage alerts", "update preferences", "view all jobs",
    "show more", "job alert", "jobs similar to", "similar jobs",
    "you might also like", "actively hiring", "be an early applicant",
    "easy apply only", "promoted", "sponsored", "save", "saved", "share",
    "indeed", "linkedin", "naukri",
}

# Label lines that carry metadata rather than a company name.
NOISE_PREFIXES = (
    "job type", "view job", "apply now", "edit profile", "keep your",
    "manage email", "help centre", "help center", "privacy policy",
    "do you want", "this job", "this message", "this email", "unsubscribe",
    "you are receiving", "learn why", "read on", "keep reading", "see matching",
    "hi ", "hello ", "dear ",
)

# Words that make a line much more likely to be the job title than a company
# name that happens to contain "security".
TITLE_SUFFIX_WORDS = (
    "intern", "internship", "engineer", "analyst", "tester", "pentester",
    "specialist", "consultant", "administrator", "admin", "developer",
    "associate", "trainee", "researcher", "scientist", "architect", "officer",
    "executive", "manager", "lead", "technician", "apprentice",
)

# Lines that are prose, not a company name.
SENTENCE_HINTS = (
    " your ", " you ", "you're", " we ", " our ", " here ", " below ", " above ",
    "matching", "recommended", "click", "tap ", "log in", "sign in", "apply ",
    "based on", "new jobs", "jobs for",
)

# Lines that are section headings, not company names.
SECTION_LABELS = {
    "introduction", "summary", "description", "job description", "overview",
    "actively recruiting", "edit alert", "this is a bad match", "be an early applicant",
    "easy apply", "promoted", "school alum", "alumni", "applicants",
    "about the job", "about the company", "responsibilities", "requirements",
    "qualifications", "benefits", "remote jobs", "jobs", "similar jobs",
    "recommended", "recommended jobs", "job details", "company", "location",
    "salary", "experience", "skills", "apply", "how to apply",
}

# A URL on one of these lines is a feedback/settings/legal link, not a posting.
NON_JOB_LINK_PREFIXES = (
    "no:", "yes:", "maybe:", "not now", "unsubscribe", "manage", "help",
    "privacy", "edit profile", "learn why", "view all", "see all",
    "see matching", "keep reading", "read on", "save", "share", "feedback",
)

DATE_RE = re.compile(
    r"^(?:\d+\s*(?:minute|hour|day|week|month)s?\s*ago|just posted|today|yesterday|"
    r"posted\s+\d+.*ago|new)\s*$", re.I)
SALARY_RE = re.compile(
    r"^(?:₹|rs\.?|inr|usd|\$)\s?[\d,.]+|\bnot disclosed\b|\bper annum\b|\blpa\b|\bpa\b",
    re.I)
# "ARM Innovations - Noida, Uttar Pradesh" puts company and location on one line.
COMPANY_LOCATION_RE = re.compile(
    r"^(?P<company>[^-–—|:·]{2,80}?)\s*[-–—·]\s*(?P<location>[^-–—|:·]{2,80})$")

EXPERIENCE_RE = re.compile(
    r"^\d+(?:\s*[-–]\s*\d+)?\s*(?:\+)?\s*(?:years?|yrs?)(?:\s+of\s+experience)?$", re.I)
URL_ONLY_RE = re.compile(r"^https?://\S+$", re.I)
EMPLOYMENT_WORDS = (
    "internship", "intern", "full-time", "full time", "part-time", "part time",
    "contract", "apprenticeship", "trainee", "fresher",
)

MAX_BLOCK_LINES = 8
MAX_TEXT = 800


def detect_portal(url: str) -> str | None:
    """Return the portal id for a URL, or None when it is not a known portal."""
    host = (urlsplit(url).hostname or "").lower()
    for domain, (portal_id, _name) in PORTAL_HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return portal_id
    return None


def portal_name(portal_id: str) -> str:
    for pid, name in PORTAL_HOSTS.values():
        if pid == portal_id:
            return name
    return portal_id.title()


def _is_job_link(url: str) -> bool:
    parts = urlsplit(url)
    path = (parts.path or "").lower()
    if not path or path == "/":
        return False
    if any(hint in path for hint in JOB_PATH_HINTS):
        return True
    # Indeed/LinkedIn email links are often opaque redirects with the posting id
    # in the query string.
    query = (parts.query or "").lower()
    if any(key in query for key in ("jk=", "jobid=", "currentjobid=", "job_id=")):
        return True
    # Tracking redirects such as ``cts.indeed.com/v3/<base64 blob>`` carry the
    # posting itself. A long opaque path segment is a single-posting link.
    for segment in path.split("/"):
        if len(segment) >= 24 and re.fullmatch(r"[a-z0-9_\-]{24,}", segment):
            return True
    return False


def _html_lines(text: str) -> str:
    """Keep the visible text *and* the hrefs, which plain text conversion drops."""
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(text, "html.parser")
    except Exception:  # noqa: BLE001 - fall back to the simple converter
        return html_to_text(text)
    for tag in soup.find_all(["a"]):
        href = str(tag.get("href") or "").strip()
        if href.startswith(("http://", "https://")):
            tag.insert_after(f"\n{href}\n")
    for block in soup.find_all(["br", "p", "div", "li", "tr", "h1", "h2", "h3", "table"]):
        block.insert_after("\n")
    tag_text = soup.get_text("\n")
    # Remove obvious script/style noise that some marketing templates embed.
    return re.sub(r"\n{2,}", "\n", tag_text)


def _clean_lines(text: str) -> list[str]:
    raw = _html_lines(text or "") if "<" in (text or "") else (text or "")
    lines: list[str] = []
    for line in raw.splitlines():
        cleaned = " ".join(line.split())
        if cleaned:
            lines.append(cleaned)
    return lines


def _looks_like_title(line: str) -> bool:
    low = line.lower()
    if len(line) < 3 or len(line) > 140:
        return False
    if low in NOISE_LINES or URL_ONLY_RE.match(line) or "@" in line or "http" in low:
        return False
    if DATE_RE.match(line) or EXPERIENCE_RE.match(line) or SALARY_RE.match(line):
        return False
    return any(word in low for word in ROLE_WORDS)


def _title_score(line: str) -> int:
    """Rank candidate title lines so a company name is never picked as the title."""
    if not _looks_like_title(line):
        return -1
    low = line.lower()
    score = 1
    if any(word in low for word in TITLE_SUFFIX_WORDS):
        score += 2
    if re.search(r"\b(?:intern|internship|trainee|apprentice)\b", low):
        score += 1
    if " at " in low or " @ " in low:
        score += 1
    return score


def _looks_like_location(line: str, known_locations: set[str]) -> bool:
    low = line.lower()
    if len(line) > 120 or "http" in low or "@" in line:
        return False
    # A company registered as "... Technologies India" contains a country name
    # but is not a place.
    words = {word.strip(".,()") for word in low.split()}
    if words & set(COMPANY_SUFFIXES):
        return False
    if low in {"remote", "hybrid", "onsite", "work from home", "wfh"}:
        return True
    if any(loc and loc in low for loc in known_locations):
        return True
    return bool(re.search(r"\b(india|bengaluru|bangalore|mumbai|pune|delhi|noida|"
                          r"gurgaon|gurugram|hyderabad|chennai|kolkata|ahmedabad|"
                          r"jaipur|indore|bhopal|kochi|coimbatore|chandigarh)\b", low))


def _looks_like_company(line: str) -> bool:
    low = line.lower()
    if len(line) < 3 or len(line) > 100:
        return False
    if low.strip(" .,-") in SECTION_LABELS:
        return False
    if " and more" in low or low.endswith(" and others"):
        return False
    if low.startswith(("jobs in ", "job in ", "apply to ")) or low.endswith(" jobs"):
        return False
    if re.match(r"^\d+\s+(school alum|alumni|applicants?|followers?)", low):
        return False
    # Short tokens like "4d" or "2h" are age labels, not companies.
    if re.fullmatch(r"\d+\s*[a-z]{0,3}", low):
        return False
    if low.startswith(("posted ", "updated ", "apply ", "view ", "new ")):
        return False
    if low in NOISE_LINES or URL_ONLY_RE.match(line) or "@" in line or "http" in low:
        return False
    if ":" in line or low.startswith(NOISE_PREFIXES):
        return False
    if line.rstrip().endswith((".", "!", "?", ",")):
        return False
    if any(hint in f" {low} " for hint in SENTENCE_HINTS):
        return False
    if low.startswith(("new ", "we ", "our ", "your ", "find ", "see ")):
        return False
    if DATE_RE.match(line) or EXPERIENCE_RE.match(line) or SALARY_RE.match(line):
        return False
    if re.fullmatch(r"(?:\d+\s*(?:-|to)?\s*)?(?:employees?|applicants?|views?|"
                    r"followers?|connections?)", low):
        return False
    if low.startswith(("http", "www.")):
        return False
    return True


def _split_title_company(line: str) -> tuple[str, str | None]:
    """Handle the common ``Title at Company`` / ``Title - Company`` form."""
    for separator in (" at ", " @ ", " – ", " — ", " - "):
        if separator in line:
            left, right = line.split(separator, 1)
            if left.strip() and right.strip() and len(right.strip()) <= 100:
                return left.strip(), right.strip()
    return line.strip(), None


COMPANY_SUFFIXES = (
    "ltd", "limited", "pvt", "private", "inc", "llc", "corp", "corporation",
    "technologies", "technology", "solutions", "systems", "services", "labs",
    "consultancy", "consulting", "academy", "group", "media", "software",
)


def _looks_like_place(value: str, known_locations: set[str]) -> bool:
    """A place is a known location, ``City, State``, or 1-3 capitalised words."""
    if not value or len(value) > 80:
        return False
    if _looks_like_location(value, known_locations):
        return True
    if "," in value:
        return True
    words = value.split()
    if not 1 <= len(words) <= 3:
        return False
    if any(word.lower().strip(".,") in COMPANY_SUFFIXES for word in words):
        return False
    return all(re.fullmatch(r"[A-Za-z][A-Za-z'.-]*", word) for word in words)


def _split_company_location(line: str, known_locations: set[str]
                            ) -> tuple[str, str] | None:
    """Split ``Company - City, State`` into its two facts."""
    match = COMPANY_LOCATION_RE.match(line.strip())
    if not match:
        return None
    company = match.group("company").strip(" -–—|:")
    location = match.group("location").strip(" -–—|:")
    if not company or not location:
        return None
    if not _looks_like_place(location, known_locations):
        return None
    if _looks_like_location(company, known_locations):
        return None
    if not _looks_like_company(company):
        return None
    return company, location


def _employment_type(block: str) -> str | None:
    low = block.lower()
    for word in EMPLOYMENT_WORDS:
        if word in low:
            if word in {"intern", "internship"}:
                return "Internship"
            if word in {"trainee", "apprenticeship"}:
                return "Graduate trainee"
            if word in {"full-time", "full time"}:
                return "Full-time"
            if word in {"part-time", "part time"}:
                return "Part-time"
            if word == "contract":
                return "Contract"
            if word == "fresher":
                return "Fresher"
    return None


def _block_around(lines: list[str], index: int) -> list[str]:
    start = max(0, index - MAX_BLOCK_LINES)
    end = min(len(lines), index + 3)
    return lines[start:end]


def _extract_listing(lines: list[str], index: int, url: str, portal: str,
                     known_locations: set[str]) -> dict[str, Any] | None:
    block = _block_around(lines, index)
    before = lines[max(0, index - MAX_BLOCK_LINES):index]

    title: str | None = None
    title_pos = -1
    best_score = 0

    # The title is often on the same line as the link: "VAPT Intern - <url>".
    current = lines[index]
    position = current.find(url)
    if position > 0:
        prefix = current[:position].strip(" -–—|·:\t")
        score = _title_score(prefix) if prefix else -1
        if score > 0:
            title, title_pos, best_score = prefix, index, score

    for offset, candidate in enumerate(before):
        score = _title_score(candidate)
        if score <= 0:
            continue
        # Later lines are closer to the link and win ties.
        if score >= best_score:
            title, title_pos, best_score = candidate, offset, score

    if title is None and index + 1 < len(lines):
        score = _title_score(lines[index + 1])
        if score > 0:
            title, title_pos = lines[index + 1], 0

    if title is None:
        return None

    title = re.sub(r"^[A-Z][\w'’-]+,\s+apply to\s+", "", title).strip()

    inline_company: str | None = None
    if " at " in title.lower() or " @ " in title.lower():
        title, inline_company = _split_title_company(title)

    if title_pos == index:
        search_lines = list(before)
    elif title_pos >= 0:
        search_lines = list(before[title_pos + 1:])
    else:
        search_lines = list(before)

    company: str | None = inline_company
    location: str | None = None

    for candidate in search_lines:
        # "Company - City, State" carries both facts on one line.
        if company is None and location is None:
            split = _split_company_location(candidate, known_locations)
            if split is not None:
                company, location = split
                continue
        if company is None:
            # Skip a second title-like line ("Cybersecurity Analyst") but keep a
            # company that merely contains a role word ("Acme Security").
            if _title_score(candidate) >= 3:
                continue
            if not _looks_like_location(candidate, known_locations) and \
                    _looks_like_company(candidate):
                company = candidate
                continue
        if location is None and _looks_like_location(candidate, known_locations) \
                and "·" not in candidate \
                and not _looks_like_title(candidate) and candidate != company:
            location = candidate
        if company is not None and location is not None:
            break

    block_text = "\n".join(block)
    employment = _employment_type(block_text)

    no_title = not title or not company
    if not title or not company:
        return {
            "portal": portal,
            "url": url,
            "title": title,
            "company": company,
            "location": location,
            "employment_type": employment,
            "text": block_text[:MAX_TEXT],
            "confidence": "low",
            "reason": "title or company missing from the alert text" if no_title else "",
        }

    confidence = "high" if location else "medium"
    return {
        "portal": portal,
        "url": url,
        "title": title,
        "company": company,
        "location": location,
        "employment_type": employment,
        "text": block_text[:MAX_TEXT],
        "confidence": confidence,
        "reason": "",
    }


def parse_listings(text: str, *, known_locations: Iterable[str] | None = None
                   ) -> list[dict[str, Any]]:
    """Parse alert email text into candidate listings.

    Returns dicts with ``portal``, ``url``, ``title``, ``company``, ``location``,
    ``employment_type``, ``text``, ``confidence`` and ``reason``. Only entries
    whose ``confidence`` is ``high`` or ``medium`` have both a title and a
    company.
    """
    locations = {str(item).strip().lower() for item in (known_locations or []) if str(item).strip()}
    lines = _clean_lines(text)
    seen: set[str] = set()
    listings: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        label = line.split("http", 1)[0].strip().lower()
        if label.startswith(NON_JOB_LINK_PREFIXES):
            continue  # "No:", "Unsubscribe:", "Edit profile:" and similar
        for raw_url in re.findall(r"https?://[^\s<>\"'\)\]]+", line):
            url = raw_url.rstrip(".,;:'\"")
            portal = detect_portal(url)
            if not portal or not _is_job_link(url):
                continue
            # Redirect links for different postings often share a path
            # (``indeed.com/rc/clk``), so the whole URL is the identity.
            if url in seen:
                continue
            listing = _extract_listing(lines, index, url, portal, locations)
            if listing is None:
                continue
            # The same posting is repeated with a different tracking URL, so a
            # confident listing is also identified by its title and company.
            identity = url
            if listing["confidence"] in {"high", "medium"}:
                identity = "{}|{}".format(
                    (listing["title"] or "").casefold(),
                    (listing["company"] or "").casefold(),
                )
            if identity in seen:
                continue
            seen.add(url)
            seen.add(identity)
            listings.append(listing)
    return listings


def listing_to_discovered(listing: dict[str, Any], *, subject: str = "",
                          sender: str = "") -> DiscoveredJob | None:
    """Convert a confident listing into a :class:`DiscoveredJob`.

    Returns None unless the title, company *and* location were all identified.
    A partial alert line (company but no place, or a shifted field) stays a
    manual action instead of becoming a job with invented detail.
    """
    if listing.get("confidence") != "high":
        return None
    title = sanitize_text(listing.get("title") or "", 300)
    company = sanitize_text(listing.get("company") or "", 200)
    if not title or not company:
        return None
    portal = listing["portal"]
    source_name = portal_name(portal)
    description = (
        f"Imported from a {source_name} job-alert email. This is a partial "
        f"listing; open the original posting to confirm the full description "
        f"before applying.\n\nAlert excerpt:\n{listing.get('text') or ''}"
    )
    return DiscoveredJob(
        source_platform=portal,
        source_url=listing["url"],
        official_url=None,
        application_url=listing["url"],
        company_name=company,
        title=title,
        location=sanitize_text(listing.get("location") or "", 240),
        employment_type=listing.get("employment_type") or "",
        description=description,
        extra={
            "alert_subject": subject[:200],
            "alert_sender": sender[:200],
            "alert_confidence": listing.get("confidence"),
            "source_portal": portal,
            "portal_requires_login": True,
        },
    )

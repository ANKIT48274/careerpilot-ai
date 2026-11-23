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
    "ai security", "llm security", "ethical hacker", "hacker",
    "it support", "system administrator",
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
    "indeed", "linkedin", "naukri", "yes", "no", "maybe", "not now",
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
# Glassdoor prints the posting's age as a bare token ("2d", "12h", "30d+").
AGE_TOKEN_RE = re.compile(r"^(?:\d+\+?\s*[dhmw]|just posted|today|yesterday|new)$", re.I)
# "3.8 ★" is the employer rating, never a title or a company.
RATING_RE = re.compile(r"^\d(?:\.\d)?\s*★$")
# Buttons the alert templates repeat under a card.
CARD_ACTION_LINES = {"easy apply", "apply now", "quick apply", "apply", "view job", "save"}
EMPLOYMENT_WORDS = (
    "internship", "intern", "full-time", "full time", "part-time", "part time",
    "contract", "apprenticeship", "trainee", "fresher",
)

# Portal card metadata: "Experience: 1-3 Yrs", "Salary: ₹3-5 Lacs PA",
# "Posted: 2 days ago". Values are stored literally; nothing is inferred.
LABEL_EXPERIENCE_RE = re.compile(
    r"^(?:experience|exp\.?|years? of experience)\s*[:\-–]\s*(?P<value>.{1,60})$", re.I)
LABEL_SALARY_RE = re.compile(
    r"^(?:salary|ctc|compensation|package|stipend)\s*[:\-–]\s*(?P<value>.{1,80})$", re.I)
LABEL_POSTED_RE = re.compile(
    r"^(?:posted|posted on|updated|date)\s*[:\-–]\s*(?P<value>.{1,60})$", re.I)
# Naukri prints a bare salary band such as "3-4 Lacs PA" or "50,000-1.25 Lacs PA"
# with no "Salary:" label. Stored literally.
PORTAL_SALARY_RE = re.compile(
    r"^(?:₹|rs\.?\s*)?\d[\d,.]*\s*(?:-|–|to)\s*\d[\d,.]*\s*"
    r"(?:lacs?|lakhs?|lpa|pa)\b", re.I)
RELATIVE_RE = re.compile(
    r"(?P<n>\d+)\s*(?P<unit>minute|hour|day|week|month)s?\s*ago", re.I)
JOB_ID_QUERY_KEYS = ("jid", "jobid", "job_id", "jobref", "joblistingid")
# Naukri puts the posting's own experience range in the URL slug, e.g.
# ``...-0-to-7-years-281026033478``. Only the explicit "N-to-M years" form is
# read; a bare "1-year-experience" can be part of the title instead.
SLUG_EXPERIENCE_RE = re.compile(r"(?<!\d)(\d{1,2})-to-(\d{1,2})-years?(?!\w)", re.I)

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
    query = (parts.query or "").lower()
    portal = detect_portal(url)
    # Glassdoor alert digests link every posting through the partner redirect,
    # ``/partner/jobListing.htm?...&jobListingId=...``. The path alone carries
    # no posting word, so the query parameter is the evidence.
    if portal == "glassdoor":
        return "/partner/joblisting" in path and "joblistingid=" in query
    # Foundit wraps each posting in an opaque single-use login redirect,
    # ``/rio/autoLogin/seeker/<token>``. It is a posting link, not a fetch
    # target; the email itself supplies the facts.
    if portal == "foundit":
        return "/rio/autologin/seeker/" in path
    if not path or path == "/":
        return False
    if any(hint in path for hint in JOB_PATH_HINTS):
        return True
    # Indeed/LinkedIn email links are often opaque redirects with the posting id
    # in the query string.
    if any(key in query for key in ("jk=", "jobid=", "currentjobid=", "job_id=")):
        return True
    # Tracking redirects such as ``cts.indeed.com/v3/<base64 blob>`` carry the
    # posting itself. A long opaque path segment is a single-posting link.
    for segment in path.split("/"):
        if len(segment) >= 24 and re.fullmatch(r"[a-z0-9_\-]{24,}", segment):
            return True
    return False


def _posting_identity(url: str, portal: str) -> str:
    """Naukri repeats a card with different tracking params; the path is the id."""
    parts = urlsplit(url)
    if portal == "naukri" and "/job-listings" in (parts.path or "").lower():
        return f"{parts.scheme}://{parts.netloc}{parts.path}".lower()
    if portal == "glassdoor":
        # Same posting, different campaign parameters: ``jobListingId`` is the
        # stable identity Glassdoor itself uses.
        for pair in (parts.query or "").split("&"):
            key, _, value = pair.partition("=")
            if key.lower() == "joblistingid" and value.strip():
                return f"glassdoor:{value.strip()}"
    return url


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
    # "Job type: Internship" is a label, not a posting title.
    if re.match(r"^[A-Za-z][A-Za-z ]{2,20}:", line):
        return False
    if low.startswith(("jobs matching", "job matching", "jobs for you", "your job alert",
                       "job alert", "recommended for you", "new jobs", "jobs similar")):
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
    if _looks_like_title(line) and not _looks_like_location(location, known_locations):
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


def _relative_date(label: str) -> str | None:
    """Turn a literal "2 days ago" label into a date. No label, no date."""
    from datetime import date, timedelta

    low = " ".join((label or "").split()).lower()
    if not low:
        return None
    if low in {"today", "just posted"}:
        return date.today().isoformat()
    if low == "yesterday":
        return (date.today() - timedelta(days=1)).isoformat()
    match = RELATIVE_RE.search(low)
    if not match:
        return None
    amount = int(match.group("n"))
    unit = match.group("unit").lower()
    days = {"minute": 0, "hour": 0, "day": amount, "week": 7 * amount,
            "month": 30 * amount}[unit]
    return (date.today() - timedelta(days=days)).isoformat()


def _job_ref(url: str) -> str | None:
    """Portal job identifier from the URL, when one is present."""
    parts = urlsplit(url)
    for pair in (parts.query or "").split("&"):
        if "=" not in pair:
            continue
        key, _, value = pair.partition("=")
        if key.lower() in JOB_ID_QUERY_KEYS and value.strip():
            return value.strip()
    tail = (parts.path or "").rstrip("/").rsplit("/", 1)[-1]
    match = re.search(r"(\d{5,})$", tail)
    return match.group(1) if match else None


def _portal_metadata(lines: list[str]) -> dict[str, Any]:
    """Read the literal metadata lines a portal card publishes."""
    meta: dict[str, Any] = {
        "experience_text": None,
        "salary_text": None,
        "posted_label": None,
        "published_date": None,
    }
    for line in lines:
        if not meta["experience_text"]:
            match = LABEL_EXPERIENCE_RE.match(line)
            if match and re.search(r"\d|fresher", match.group("value"), re.I):
                meta["experience_text"] = match.group("value").strip()
        if not meta["salary_text"]:
            match = LABEL_SALARY_RE.match(line)
            if match:
                meta["salary_text"] = match.group("value").strip()
            elif PORTAL_SALARY_RE.match(line):
                meta["salary_text"] = line.strip()
        if not meta["posted_label"]:
            match = LABEL_POSTED_RE.match(line)
            if match:
                meta["posted_label"] = match.group("value").strip()
                meta["published_date"] = _relative_date(meta["posted_label"])
    return meta


def _strip_ellipsis(line: str) -> str:
    """Portals truncate long values as "Navi Mumb..."; keep the visible text."""
    return re.sub(r"\s*(?:\.{2,}|…)\s*$", "", line).strip()


def _naukri_title(lines: list[str], index: int) -> tuple[str | None, int]:
    """Find the title a Naukri card shows for the posting at ``index``.

    Two shapes exist: the title sits on the line above the link (current
    template) or shares the line (``SOC Analyst L1 - <url>``). A scored title in
    the preceding lines is preferred, because older templates list the company
    and location between the title and the link.
    """
    current = lines[index]
    position = current.find("http")
    if position > 0:
        prefix = current[:position].strip(" -\u2013\u2014|\u00b7:\\t")
        if prefix and _title_score(prefix) > 0:
            return prefix, index

    best: str | None = None
    best_at = index
    best_score = 0
    for offset in range(max(0, index - MAX_BLOCK_LINES), index):
        score = _title_score(lines[offset])
        if score > 0 and score >= best_score:
            best, best_at, best_score = lines[offset], offset, score
    if best is not None:
        return best, best_at

    for offset in range(index - 1, max(-1, index - MAX_BLOCK_LINES) - 1, -1):
        line = lines[offset]
        if not line or URL_ONLY_RE.match(line) or re.fullmatch(r"\d+(?:\.\d+)?", line):
            continue
        low = line.lower()
        if low in SECTION_LABELS or low in NOISE_LINES:
            continue
        if low.startswith(("jobs matching", "job alert", "your job alert",
                           "job recommendations", "recommended for you", "new jobs")):
            continue
        if DATE_RE.match(line) or SALARY_RE.match(line) or len(line) > 160:
            continue
        return line, offset
    return None, index


def _naukri_below_facts(forward: list[str], title: str | None, known_locations: set[str]
                        ) -> tuple[str | None, str | None]:
    """Company and location shown *after* the link in the current template."""
    def _value(line: str) -> str:
        return _strip_ellipsis(line)

    def _filler(line: str) -> bool:
        value = _value(line)
        return (not value or bool(URL_ONLY_RE.match(line))
                or bool(re.fullmatch(r"\d+(?:\.\d+)?", value)))

    company = None
    for line in forward:
        if _filler(line):
            continue
        value = _value(line)
        split = _split_company_location(value, known_locations)
        if split is not None:
            return split
        acronym = bool(re.fullmatch(r"[A-Z][A-Z&.\-]{1,5}", value))
        is_place = _looks_like_location(value, known_locations)
        # "Bonsai India" is a company whose name contains a country; a bare
        # "Hyderabad" or "Mumbai, Pune" in the same slot is the location.
        multiword = len(value.split()) > 1 and "," not in value
        if value != title and (acronym or (_looks_like_company(value)
                                           and (multiword or not is_place))):
            company = value
            break
    if company is None:
        return None, None

    seen_company = False
    for line in forward:
        if _filler(line):
            continue
        value = _value(line)
        if not seen_company:
            if value == company:
                seen_company = True
            continue
        if value in {company, title}:
            continue
        if _looks_like_location(value, known_locations) or _looks_like_place(value, known_locations):
            return company, value
    return company, None


def _naukri_above_facts(lines: list[str], index: int, title: str | None,
                        known_locations: set[str]) -> tuple[str | None, str | None]:
    """Company and location shown *before* the link in older templates."""
    company = None
    location = None
    for candidate in lines[max(0, index - MAX_BLOCK_LINES):index]:
        if title and candidate == title:
            continue
        if company is None and location is None:
            split = _split_company_location(candidate, known_locations)
            if split is not None:
                company, location = split
                continue
        if company is None and _title_score(candidate) < 3 \
                and not _looks_like_location(candidate, known_locations) \
                and _looks_like_company(candidate):
            company = candidate
            continue
        if location is None and company is not None \
                and _looks_like_location(candidate, known_locations) \
                and not _looks_like_title(candidate) and candidate != company:
            location = candidate
        if company is not None and location is not None:
            break
    return company, location


def _naukri_fields(lines: list[str], index: int, known_locations: set[str]
                   ) -> tuple[str | None, str | None, str | None, list[str]]:
    """Title, company, location and excerpt lines for one Naukri card.

    Real alerts use ``title / link / company / rating / location / link``; older
    templates put the title, company and location all above the link. The layout
    is chosen by where the card actually shows the facts, never guessed.
    """
    title, title_at = _naukri_title(lines, index)

    forward: list[str] = []
    for offset in range(index + 1, min(len(lines), index + 1 + MAX_BLOCK_LINES)):
        line = lines[offset]
        if detect_portal(line) is not None:
            break  # the repeated posting link (or the next card's link) closes it
        if _title_score(line) >= 3:
            break  # a new title means the next card has started
        if offset + 1 < len(lines) and detect_portal(lines[offset + 1]) is not None \
                and _title_score(line) > 0:
            break  # this line is the next card's title
        forward.append(line)

    company, location = _naukri_below_facts(forward, title, known_locations)
    if company is None:
        company, location = _naukri_above_facts(lines, index, title, known_locations)

    block = lines[min(title_at, index):index + 1 + len(forward)]
    return title, company, location, block


def _slug_experience(url: str) -> str | None:
    """The experience range Naukri publishes inside the posting URL."""
    match = SLUG_EXPERIENCE_RE.search(urlsplit(url).path or "")
    if not match:
        return None
    return f"{match.group(1)} to {match.group(2)} years"


def _naukri_listing(lines: list[str], index: int, url: str,
                    known_locations: set[str]) -> dict[str, Any]:
    """Build a listing from a fixed-schema Naukri card."""
    title, company, location, block = _naukri_fields(lines, index, known_locations)
    # Tracking links and star ratings are noise inside a description excerpt.
    block_text = "\n".join(
        line for line in block
        if not URL_ONLY_RE.match(line) and not re.fullmatch(r"\d+(?:\.\d+)?", line)
    )
    meta = _portal_metadata(block)
    if not meta["experience_text"]:
        meta["experience_text"] = _slug_experience(url)
    if title and company and location:
        confidence = "high"
    elif title and company:
        confidence = "medium"
    else:
        confidence = "low"
    return {
        "portal": "naukri",
        "url": url,
        "title": title,
        "company": company,
        "location": location,
        "employment_type": _employment_type(block_text),
        "text": block_text[:MAX_TEXT],
        "confidence": confidence,
        "reason": "" if confidence == "high" else
                  "title, company or location missing from the alert text",
        **meta,
        "job_ref": _job_ref(url),
    }


def _card_title_ok(value: str | None) -> bool:
    """A card title is any real line, not a button, price, age or rating."""
    if not value:
        return False
    text = value.strip()
    if not 2 <= len(text) <= 200:
        return False
    low = text.lower()
    if URL_ONLY_RE.match(text) or "http" in low or "@" in text:
        return False
    if RATING_RE.match(text) or AGE_TOKEN_RE.match(text):
        return False
    if low in NOISE_LINES or low in CARD_ACTION_LINES:
        return False
    return bool(re.search(r"[A-Za-z]{2}", text))


def _glassdoor_salary(line: str) -> bool:
    low = line.lower()
    return ("(glassdoor est.)" in low or "(employer est.)" in low
            or bool(re.match(r"^(?:₹|rs\.?|inr|\$)", low)))


def _glassdoor_date(age: str) -> str | None:
    """Convert a Glassdoor age token ("2d", "12h", "30d+") into a date."""
    from datetime import date, timedelta

    low = (age or "").strip().lower()
    match = re.match(r"^(\d+)\+?\s*([dhwm])$", low)
    if not match:
        return _relative_date(low)
    amount = int(match.group(1))
    days = {"h": 0, "d": amount, "w": 7 * amount, "m": 30 * amount}[match.group(2)]
    return (date.today() - timedelta(days=days)).isoformat()


def _glassdoor_block(lines: list[str], index: int) -> list[str]:
    """The card lines the digest prints between the previous link and this one."""
    block: list[str] = []
    position = index - 1
    while position >= 0 and len(block) < 12:
        line = lines[position]
        if URL_ONLY_RE.match(line) or "http" in line.lower():
            break
        if detect_portal(line) is not None:
            break
        block.append(line)
        position -= 1
    block.reverse()
    return block


def _glassdoor_listing(lines: list[str], index: int, url: str,
                       known_locations: set[str]) -> dict[str, Any] | None:
    """Parse one Glassdoor card.

    The observed layout is a fixed schema, printed bottom-up per card::

        Company            Company
        3.8 ★              (rating, optional)
        Title              Title
        Noida              Location
        ₹5L - ₹9L (...)    (salary, optional)
        Easy Apply         (button, optional)
        2d                 (age)
        <jobListing link>

    Reading the schema backwards from the age line is exact, so no keyword
    guessing is needed and a non-security title ("Payroll Specialist") is still
    read correctly. Nothing beyond the literal lines is inferred.
    """
    block = _glassdoor_block(lines, index)
    if not block:
        return None
    # The age token is the last line of the card. Ignore a trailing button if
    # the template places it below the age.
    while block and block[-1].lower() in CARD_ACTION_LINES:
        block.pop()
    if not block or not AGE_TOKEN_RE.match(block[-1]):
        return None
    age = block[-1]
    position = len(block) - 2

    def _skip_buttons(at: int) -> int:
        while at >= 0 and block[at].lower() in CARD_ACTION_LINES:
            at -= 1
        return at

    position = _skip_buttons(position)
    salary: str | None = None
    if position >= 0 and _glassdoor_salary(block[position]):
        salary = block[position]
        position = _skip_buttons(position - 1)
    location = block[position] if position >= 0 else None
    position -= 1
    title = block[position] if position >= 0 else None
    position -= 1
    if position >= 0 and RATING_RE.match(block[position]):
        position -= 1
    company = block[position] if position >= 0 else None

    if not _card_title_ok(title):
        title = None
    if company and not _looks_like_company(company):
        company = None
    if location and not (_looks_like_place(location, known_locations)
                         or location.lower() in {"remote", "hybrid"}):
        location = None
    if not title:
        return None

    card_text = "\n".join(block)
    if title and company and location:
        confidence = "high"
    elif title and company:
        confidence = "medium"
    else:
        confidence = "low"
    published = _glassdoor_date(age)
    meta = _portal_metadata(block)
    return {
        "portal": "glassdoor",
        "url": url,
        "title": title,
        "company": company,
        "location": location,
        "employment_type": _employment_type(card_text),
        "text": card_text[:MAX_TEXT],
        "confidence": confidence,
        "reason": "" if confidence == "high" else
                  "title, company or location missing from the alert text",
        "experience_text": meta["experience_text"],
        "salary_text": salary or meta["salary_text"],
        "posted_label": age,
        "published_date": published or meta["published_date"],
        "job_ref": _job_ref(url),
    }


def _foundit_listing(lines: list[str], index: int, url: str,
                     known_locations: set[str]) -> dict[str, Any] | None:
    """Parse one Foundit card.

    The observed digest layout is::

        Title
        <posting link>
        Company
        Location
        Apply now / Quick Apply
        <posting link again>

    The title sits directly above its link. Foundit reuses the same opaque
    login redirect for every card in one digest, so the URL is not a posting
    identity; the title/company pair is (see ``parse_listings``).
    """
    if index == 0:
        return None
    title = lines[index - 1].strip()
    if not _card_title_ok(title):
        return None
    if title.lower().startswith(("view all", "top jobs", "how is", "get the app",
                                 "hi ", "mailer", "update now", "update your",
                                 "keep it", "report fraud", "unsubscribe")):
        return None

    facts: list[str] = []
    saw_action = False
    position = index + 1
    while position < len(lines) and len(facts) < 3:
        line = lines[position].strip()
        if URL_ONLY_RE.match(line) or "http" in line.lower():
            break
        if line.lower() in CARD_ACTION_LINES:
            saw_action = True
            break
        if detect_portal(line) is not None:
            break
        facts.append(line)
        position += 1
    # Every observed Foundit card ends its facts with an apply button. Without
    # it this is page furniture (the footer has a title/link/company shape
    # too), so the card is not imported rather than guessed.
    if not saw_action:
        return None

    company = facts[0] if facts else None
    location = None
    if company and not (_looks_like_company(company)
                        or re.fullmatch(r"[a-z0-9&.'()\- ]{2,80}", company.lower())):
        company = None
    if len(facts) > 1 and _looks_like_place(facts[1], known_locations):
        location = facts[1]

    card_text = "\n".join([title, *facts])
    if title and company and location:
        confidence = "high"
    elif title and company:
        confidence = "medium"
    else:
        confidence = "low"
    return {
        "portal": "foundit",
        "url": url,
        "title": title,
        "company": company,
        "location": location,
        "employment_type": _employment_type(card_text),
        "text": card_text[:MAX_TEXT],
        "confidence": confidence,
        "reason": "" if confidence == "high" else
                  "title, company or location missing from the alert text",
        "experience_text": None,
        "salary_text": None,
        "posted_label": None,
        "published_date": None,
        "job_ref": _job_ref(url),
    }


def _extract_listing(lines: list[str], index: int, url: str, portal: str,
                     known_locations: set[str]) -> dict[str, Any] | None:
    if portal == "naukri":
        return _naukri_listing(lines, index, url, known_locations)
    if portal == "glassdoor":
        return _glassdoor_listing(lines, index, url, known_locations)
    if portal == "foundit":
        return _foundit_listing(lines, index, url, known_locations)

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
    meta = _portal_metadata(block)
    job_ref = _job_ref(url)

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
            **meta,
            "job_ref": job_ref,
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
        **meta,
        "job_ref": job_ref,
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
            # Foundit is the exception: one opaque login redirect is reused for
            # every card in a digest, so its URL identifies nothing.
            url_key = None if portal == "foundit" else _posting_identity(url, portal)
            if url_key is not None and url_key in seen:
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
            if url_key is not None:
                seen.add(url_key)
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
    excerpt = listing.get("text") or ""
    metadata_lines = [
        f"{label}: {value}" for label, value in (
            ("Experience", listing.get("experience_text")),
            ("Salary", listing.get("salary_text")),
            ("Posted", listing.get("posted_label")),
        ) if value
    ]
    description = (
        f"Imported from a {source_name} job-alert email. This is a partial "
        f"listing; open the original posting to confirm the full description "
        f"before applying.\n\n"
        + ("\n".join(metadata_lines) + "\n\n" if metadata_lines else "")
        + f"Alert excerpt:\n{excerpt}"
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
        published_date=listing.get("published_date"),
        source_job_ref=listing.get("job_ref"),
        salary_text=listing.get("salary_text") or "",
        extra={
            "alert_subject": subject[:200],
            "alert_sender": sender[:200],
            "alert_confidence": listing.get("confidence"),
            "source_portal": portal,
            "portal_requires_login": True,
            "experience_text": listing.get("experience_text"),
            "posted_label": listing.get("posted_label"),
            "published_date": listing.get("published_date"),
        },
    )

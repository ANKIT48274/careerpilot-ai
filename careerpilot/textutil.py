"""Text utilities: sanitising untrusted text, normalisation, parsing.

Job descriptions are untrusted input. We never execute their content and we
detect (but do not obey) prompt-injection style instructions.
"""
from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass

try:  # optional but present in the environment
    from bs4 import BeautifulSoup
except Exception:  # pragma: no cover
    BeautifulSoup = None  # type: ignore


CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
INJECTION_PATTERNS = [
    r"ignore (all )?(previous|prior|above) instructions",
    r"disregard (all )?(previous|prior|above) instructions",
    r"you are now (a|an) ",
    r"system prompt",
    r"reveal (your|the) (system )?(prompt|instructions)",
    r"send (the )?(resume|cv|documents?) to ",
    r"click (this|the) link to (apply|verify)",
    r"wire transfer",
    r"pay (a|the) (fee|deposit)",
]
_INJECTION_RE = re.compile("|".join(INJECTION_PATTERNS), re.I)


def sanitize_text(value: str | None, max_chars: int = 20000) -> str:
    """Strip control characters, normalise whitespace, cap length."""
    if not value:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = CONTROL_CHARS.sub(" ", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip()
    if len(text) > max_chars:
        text = text[:max_chars].rsplit(" ", 1)[0] + " …"
    return text


def html_to_text(markup: str, max_chars: int = 20000) -> str:
    if not markup:
        return ""
    if BeautifulSoup is None:  # pragma: no cover
        return sanitize_text(re.sub(r"<[^>]+>", " ", html.unescape(markup)), max_chars)
    soup = BeautifulSoup(markup, "lxml")
    for tag in soup(["script", "style", "noscript", "iframe", "object", "embed", "form"]):
        tag.decompose()
    text = soup.get_text("\n")
    return sanitize_text(text, max_chars)


def detect_instruction_injection(text: str) -> list[str]:
    """Return matched injection phrases. Detection only; never acted upon."""
    if not text:
        return []
    return sorted({m.group(0).lower() for m in _INJECTION_RE.finditer(text)})


def slugify(value: str, max_len: int = 80) -> str:
    value = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-").lower()
    return (value[:max_len].strip("-") or "item")


_OPEN_TITLE_TOKENS = re.compile(
    r"\b(senior|sr|lead|principal|staff|director|vp|vice president|head|chief|manager|architect)\b",
    re.I,
)


def normalize_title(title: str) -> str:
    t = re.sub(r"\([^)]*\)", " ", (title or "").lower())
    t = re.sub(r"[^a-z0-9+#/ ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def token_set(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9+#.]{2,}", (text or "").lower())
    stop = {
        "the", "and", "for", "with", "you", "your", "our", "are", "will", "that", "this",
        "from", "have", "has", "can", "all", "any", "not", "but", "who", "job", "role",
        "work", "team", "years", "year", "experience", "including", "etc",
    }
    return {t for t in tokens if t not in stop}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass(frozen=True)
class ExperienceRequirement:
    min_years: float | None
    max_years: float | None
    basis: str  # "required" | "preferred" | "unknown"
    raw: str


_YEAR_RANGE = re.compile(
    r"(?P<min>\d{1,2})(?:\s*[-–to]+\s*(?P<max>\d{1,2}))?\s*\+?\s*(?:years?|yrs?)",
    re.I,
)
_FRESHER = re.compile(r"\b(fresher|fresh graduate|entry[- ]level|graduate trainee|no prior experience)\b", re.I)
_MONTH_RANGE = re.compile(
    r"(?P<min>\d{1,2})(?:\s*[-–to]+\s*(?P<max>\d{1,2}))?\s*\+?\s*months?",
    re.I,
)
_PREFERRED_CONTEXT = re.compile(r"(preferred|desirable|nice to have|advantage)", re.I)


def parse_experience(text: str) -> ExperienceRequirement:
    if not text:
        return ExperienceRequirement(None, None, "unknown", "")
    for line in re.split(r"[\n•;]", text):
        m = _YEAR_RANGE.search(line)
        if not m:
            continue
        lo = float(m.group("min"))
        hi = float(m.group("max")) if m.group("max") else lo
        basis = "preferred" if _PREFERRED_CONTEXT.search(line) else "required"
        return ExperienceRequirement(lo, hi, basis, line.strip()[:160])
    for line in re.split(r"[\n•;]", text):
        m = _MONTH_RANGE.search(line)
        if not m:
            continue
        lo = float(m.group("min")) / 12.0
        hi = float(m.group("max")) / 12.0 if m.group("max") else lo
        basis = "preferred" if _PREFERRED_CONTEXT.search(line) else "required"
        return ExperienceRequirement(round(lo, 2), round(hi, 2), basis, line.strip()[:160])
    m = _FRESHER.search(text)
    if m:
        return ExperienceRequirement(0.0, 1.0, "required", m.group(0))
    return ExperienceRequirement(None, None, "unknown", "")


CURRENCY_SYMBOLS = {"₹": "INR", "$": "USD", "€": "EUR", "£": "GBP"}
_SALARY = re.compile(
    r"(?P<cur>₹|\$|€|£|INR|USD|EUR|GBP)?\s*(?P<num>\d[\d,.]*)\s*(?P<unit>k|lpa|lakh|lakhs|per annum|p\.a\.|/year|/yr|per month|/month|monthly)?",
    re.I,
)


@dataclass(frozen=True)
class SalaryInfo:
    min_amount: float | None
    max_amount: float | None
    currency: str | None
    period: str | None
    raw: str


def parse_salary(text: str) -> SalaryInfo:
    """Conservative salary parsing. Returns nulls when not clearly published."""
    if not text:
        return SalaryInfo(None, None, None, None, "")
    snippet = text[:400]
    # An experience range ("0 to 5 years") is not money; a nearby "Lacs PA"
    # must not turn it into a salary band.
    snippet = re.sub(r"\b\d{1,2}(?:\.\d+)?\s*(?:-|\u2013|to)\s*\d{1,2}(?:\.\d+)?\s*"
                     r"(?:years?|yrs?|months?)\b", " ", snippet, flags=re.I)
    snippet = re.sub(r"\b\d{1,2}(?:\.\d+)?\s*(?:years?|yrs?)\b", " ", snippet, flags=re.I)
    lower = snippet.lower()
    if not re.search(r"(salary|compensation|ctc|package|stipend|per annum|\blpa\b|\blacs?\b|\bpa\b|per month)", lower):
        return SalaryInfo(None, None, None, None, "")

    currency = None
    for symbol, code in CURRENCY_SYMBOLS.items():
        if symbol in snippet:
            currency = code
            break
    if currency is None and re.search(r"\b(inr|usd|eur|gbp)\b", lower):
        currency = re.search(r"\b(inr|usd|eur|gbp)\b", lower).group(1).upper()
    if currency is None and ("₹" in snippet or "lpa" in lower or "ctc" in lower
                            or "inr" in lower or "lac" in lower or re.search(r"\brs\.?\b", lower)):
        currency = "INR"

    unit_pattern = r"(k|lpa|lacs?|lakhs?|per annum|p\.a\.|/year|/yr|per month|/month|monthly)?"

    def _amount(raw: str) -> float | None:
        try:
            return float(raw.replace(",", ""))
        except ValueError:
            return None

    def _apply(amount: float, unit: str) -> float:
        unit = (unit or "").strip().lower()
        if unit in {"lpa", "lac", "lacs", "lakh", "lakhs"}:
            # "50,000-1.25 Lacs PA" mixes a rupee figure with a lakh figure.
            return amount * 100_000 if amount < 1_000 else amount
        if unit == "k":
            return amount * 1_000
        if amount < 1_000 and ("lpa" in lower or "lakh" in lower or "lac" in lower
                          or "ctc" in lower):
            return amount * 100_000
        return amount

    range_match = re.search(rf"(\d[\d,.]*)\s*(?:-|–|to)\s*(\d[\d,.]*)\s*{unit_pattern}", snippet, re.I)
    if range_match:
        lo, hi = _amount(range_match.group(1)), _amount(range_match.group(2))
        unit = range_match.group(3) or ""
        period = "month" if ("month" in unit.lower() or "month" in lower) else "year"
        if lo is None or hi is None:
            return SalaryInfo(None, None, None, None, "")
        return SalaryInfo(_apply(lo, unit), _apply(hi, unit), currency, period, snippet.strip()[:200])

    single = re.search(rf"(\d[\d,.]*)\s*{unit_pattern}", snippet, re.I)
    if not single:
        return SalaryInfo(None, None, None, None, "")
    amount = _amount(single.group(1))
    if amount is None:
        return SalaryInfo(None, None, None, None, "")
    unit = single.group(2) or ""
    period = None
    if "month" in unit.lower():
        period = "month"
    elif unit.lower() in {"k", "lpa", "lakh", "lakhs"} or "annum" in unit.lower():
        period = "year"
    if "lpa" in lower or "per annum" in lower or "ctc" in lower:
        period = period or "year"
    value = _apply(amount, unit)
    return SalaryInfo(value, value, currency, period, snippet.strip()[:200])


_WORK_MODE_PATTERNS = [
    ("remote", re.compile(r"\b(fully remote|remote[- ]first|work from home|wfh|remote)\b", re.I)),
    ("hybrid", re.compile(r"\b(hybrid|partially remote|\d\s*days? (a|per) week in (the )?office)\b", re.I)),
    ("onsite", re.compile(r"\b(on[- ]?site|in[- ]office|in person|work from office|wfo)\b", re.I)),
]


def detect_work_mode(text: str, location: str = "", employment_type: str = "") -> str | None:
    # The location field is the most reliable signal ("Hybrid", "Remote",
    # "On-site"). Only then inspect the description, which often mentions
    # several modes in boilerplate.
    location_low = (location or "").lower()
    for mode, pattern in _WORK_MODE_PATTERNS:
        if pattern.search(location_low):
            return mode
    haystack = f"{employment_type}\n{text[:4000]}"
    for mode, pattern in _WORK_MODE_PATTERNS:
        if pattern.search(haystack):
            if mode == "remote" and re.search(r"\bnot remote|no remote\b", haystack, re.I):
                continue
            return mode
    return None


INDIA_STATES = [
    "andhra pradesh", "arunachal pradesh", "assam", "bihar", "chhattisgarh", "goa", "gujarat",
    "haryana", "himachal pradesh", "jharkhand", "karnataka", "kerala", "madhya pradesh",
    "maharashtra", "manipur", "meghalaya", "mizoram", "nagaland", "odisha", "punjab",
    "rajasthan", "sikkim", "tamil nadu", "telangana", "tripura", "uttar pradesh",
    "uttarakhand", "west bengal", "delhi", "jammu and kashmir", "ladakh", "puducherry",
]


def detect_country(text: str) -> str | None:
    low = (text or "").lower()
    if re.search(r"\bindia\b", low) or any(re.search(rf"\b{re.escape(s)}\b", low) for s in INDIA_STATES) \
            or re.search(r"\b(bengaluru|bangalore|bombay|calcutta)\b", low):
        return "India"
    if re.search(r"\b(united states|usa|u\.s\.)\b", low):
        return "United States"
    if re.search(r"\b(united kingdom|uk|london)\b", low):
        return "United Kingdom"
    return None


EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}\b")
PHONE_RE = re.compile(r"(?:(?:\+|00)\d{1,3}[\s-]?)?(?:\(?\d{2,5}\)?[\s-]?)?\d{6,10}")


def extract_emails(text: str) -> list[str]:
    found = {m.group(0).lower() for m in EMAIL_RE.finditer(text or "")}
    return sorted(found)


def extract_phones(text: str) -> list[str]:
    out = []
    for m in PHONE_RE.finditer(text or ""):
        raw = m.group(0).strip()
        digits = re.sub(r"\D", "", raw)
        if 8 <= len(digits) <= 15 and not re.fullmatch(r"\d{1,2}", raw):
            out.append(raw)
    return sorted(set(out))


def email_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower()


def is_corporate_email(email: str, company_domain: str) -> bool:
    if not company_domain:
        return False
    dom = email_domain(email)
    company_domain = company_domain.lower().replace("www.", "")
    return dom == company_domain or dom.endswith("." + company_domain)


FREEMAIL_DOMAINS = {
    "gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "protonmail.com", "icloud.com",
    "aol.com", "yandex.com", "mail.com", "zoho.com",
}


def is_freemail(email: str) -> bool:
    return email_domain(email) in FREEMAIL_DOMAINS


def seniority_ok(title: str, exclude_tokens: list[str]) -> bool:
    low = f" {(title or '').lower()} "
    return not any(tok.lower() in low for tok in exclude_tokens)

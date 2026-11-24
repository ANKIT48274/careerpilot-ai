"""Fill and submit public ATS application forms with Playwright.

Only forms a candidate can reach without an account are handled:

===================  ==========================================================
Greenhouse           ``job-boards.greenhouse.io``, ``boards.greenhouse.io``
Lever                ``jobs.lever.co``
Ashby                ``jobs.ashbyhq.com``
Workable             ``jobs.workable.com``, ``apply.workable.com``
SmartRecruiters      ``jobs.smartrecruiters.com`` (public Easy Apply form)
Recruitee            ``*.recruitee.com``
Breezy               ``*.breezy.hr``
Teamtailor           ``*.teamtailor.com``
BambooHR             ``*.bamboohr.com``
Personio             ``*.jobs.personio.de``
Pinpoint             ``*.pinpointhq.com``
Zoho Recruit         ``*.zohorecruit.in``
Keka                 ``*.keka.com``
===================  ==========================================================

Portals that require a login (Naukri, LinkedIn Easy Apply, Indeed account,
Workday accounts) are deliberately out of scope; they stay manual links.

The rules this module keeps:

* fill only truthful values from the private contact file and the saved
  application answers; an unknown required question stops the run;
* never solve, farm or bypass a captcha. If a challenge appears, the attempt is
  blocked and the candidate finishes it by hand;
* a screenshot is saved before and after the submit click, and field *values*
  are never written to the audit file, only labels;
* ``submit=False`` fills the form and stops, so the candidate can review it.

The generic filler is the part that makes this work across many boards: it
resolves a real label for every control (label element, ``aria-labelledby``,
wrapper text), answers the standard identity fields, handles ``<select>``,
radio groups and checkbox groups, picks "decline to answer" on equal-opportunity
questions, uploads the resume and stops on anything it cannot answer truthfully.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROVIDER_HOSTS: dict[str, tuple[str, ...]] = {
    "greenhouse": ("job-boards.greenhouse.io", "boards.greenhouse.io",
                   "boards.eu.greenhouse.io", "job-boards.eu.greenhouse.io"),
    "lever": ("jobs.lever.co", "jobs.eu.lever.co"),
    "ashby": ("jobs.ashbyhq.com",),
    "workable": ("jobs.workable.com", "apply.workable.com", ".workable.com"),
    "smartrecruiters": ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"),
    "recruitee": (".recruitee.com",),
    "breezy": (".breezy.hr",),
    "teamtailor": (".teamtailor.com",),
    "bamboohr": (".bamboohr.com",),
    "personio": (".jobs.personio.de", ".jobs.personio.com"),
    "pinpoint": (".pinpointhq.com",),
    "zohorecruit": (".zohorecruit.in", ".zohorecruit.com"),
    "keka": (".keka.com",),
}

SUPPORTED = tuple(PROVIDER_HOSTS)

# Hosts whose forms have been driven end to end; the others are detected and can
# be switched on in configuration, but stay off until they are verified live.
DEFAULT_PROVIDERS = ("greenhouse", "lever", "ashby", "workable")

CHROME_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")

CONFIRM_PHRASES = (
    "application submitted",
    "application has been submitted",
    "thank you for applying",
    "thanks for applying",
    "thank you for your application",
    "application received",
    "we have received your application",
    "we've received your application",
    "your application was submitted",
    "successfully submitted",
    "track your application",
    "you have already applied",
    "already applied to this job",
)

CAPTCHA_MARKERS = (
    'iframe[title*="challenge" i]',
    'iframe[src*="challenges.cloudflare.com"]',
    'iframe[src*="turnstile"]',
    'iframe[src*="recaptcha"][src*="bframe"]',
    'iframe[src*="hcaptcha"][title*="challenge" i]',
    "#challenge-stage",
    "div.h-captcha iframe",
)

SUBMIT_ERROR_TEXT = ("there was an error", "error uploading", "invalid file",
                     "file type is not allowed", "please fix the", "something went wrong")

HUMAN_CHECK_TEXT = ("verify you are human", "i'm not a robot", "i am not a robot",
                    "confirm you are human", "verification required",
                    "slide right to secure your access",
                    "unusual activity from your device",
                    "complete the security check")

CLOSED_MARKERS = (
    "job you are looking for is no longer open",
    "this job is no longer open",
    "no longer accepting applications",
    "this position has been filled",
    "this job has expired",
    "job posting has expired",
    "this posting is closed",
    "the job you requested could not be found",
    "this job is no longer available",
)

COOKIE_BUTTONS = ("accept all", "accept all cookies", "accept cookies", "allow all",
                  "i agree", "agree", "got it", "ok", "decline all", "reject all",
                  "only necessary", "necessary only")

OPEN_FORM_BUTTONS = ("apply now", "apply for this job", "apply to this job",
                     "i'm interested", "im interested", "apply", "start application")

FIELD_STOPWORDS = {"", "attach", "attach resume", "attach resume/cv", "enter manually",
                   "dropbox", "google drive", "search", "country"}


@dataclass
class FormOutcome:
    provider: str
    url: str
    status: str                     # submitted | filled | blocked | closed | failed
    reason: str = ""
    filled: list[str] = field(default_factory=list)
    unanswered: list[str] = field(default_factory=list)
    confirmation: str = ""
    screenshots: list[str] = field(default_factory=list)
    final_url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider, "url": self.url, "status": self.status,
            "reason": self.reason, "filled": list(self.filled),
            "unanswered": list(self.unanswered),
            "confirmation": self.confirmation,
            "screenshots": list(self.screenshots),
            "final_url": self.final_url,
        }


def detect_provider(url: str | None) -> str | None:
    """Return the ATS family for a URL, or None when it is not a public form."""
    from urllib.parse import urlparse

    if not url:
        return None
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = (parsed.netloc or "").lower().removeprefix("www.")
    if not host:
        return None
    for provider, patterns in PROVIDER_HOSTS.items():
        for pattern in patterns:
            if pattern.startswith("."):
                if host.endswith(pattern):
                    return provider
            elif host == pattern or host.endswith("." + pattern):
                return provider
    return None


def apply_url(url: str, provider: str | None = None) -> str:
    """The page that carries the form, not just the posting."""
    provider = provider or detect_provider(url)
    if provider == "lever" and not url.rstrip("/").endswith("/apply"):
        return url.rstrip("/") + "/apply"
    if provider == "smartrecruiters" and "oneclick-ui" not in url and "oga=" not in url:
        # The public Easy Apply form lives behind ?oga=true, which redirects to
        # the oneclick-ui page; the posting page alone carries no form.
        return url + ("&" if "?" in url else "?") + "oga=true"
    return url


# --------------------------------------------------------------------------
# truthful answers
def _norm(text: str) -> str:
    return " ".join((text or "").lower().replace("*", " ").split())


QUESTIONS = (
    # (answer key, label patterns)
    ("summary", (r"\bsummary\b", r"professional summary", r"about you")),
    ("linkedin", (r"\blinkedin\b",)),
    ("github", (r"\bgithub\b",)),
    ("portfolio", (r"\bportfolio\b", r"personal website", r"personal site")),
    ("website", (r"\bwebsite\b", r"\bblog\b")),
    ("current_company", (r"current company", r"present company", r"current employer")),
    ("current_ctc", (r"current\s+(?:annual\s+)?(?:ctc|salary|compensation|package)",
                     r"annual ctc")),
    ("expected_ctc", (r"expected\s+(?:annual\s+)?(?:ctc|salary|compensation|package)",
                      r"salary expectation", r"ctc expectation")),
    ("notice_period", (r"notice period", r"earliest availability",
                       r"availability to join", r"when can you (?:join|start)")),
    ("managed_pocs", (r"pocs?\b.{0,40}end[- ]to[- ]end", r"end[- ]to[- ]end.{0,40}\bpocs?\b",
                      r"managed.{0,20}\bpocs?\b")),
    ("years_experience", (r"years of experience", r"year of experience",
                          r"total experience", r"experience in years",
                          r"how many years")),
    ("city", (r"current location", r"current city", r"where are you based",
              r"\bcity\b", r"\blocation\b")),
)

# Questions that are optional by law or by design; leaving them blank is correct.
SKIP_LABELS = ("gender", "veteran", "disability", "race", "ethnicity", "pronoun",
               "cover letter", "how did you hear", "referral", "privacy notice")

DECLINE_OPTION = re.compile(
    r"decline|prefer not|not to (?:say|disclose|answer)|don'?t wish|do not wish|"
    r"i don'?t want|no answer|rather not", re.IGNORECASE)
CONSENT_OPTION = re.compile(r"\bi agree\b|\bconsent\b|\backnowledge\b|\baccept\b",
                            re.IGNORECASE)


def answer_for(label: str, contact: dict[str, str],
               answers: dict[str, str]) -> str | None:
    """A truthful value for a form question, or None when nothing is known."""
    text = _norm(label)
    if not text or text in FIELD_STOPWORDS:
        return None
    for key, patterns in QUESTIONS:
        if any(re.search(pattern, text) for pattern in patterns):
            value = answers.get(key) or contact.get(key)
            return str(value).strip() if value else None
    if re.search(r"first name|given name|forename", text):
        return contact.get("first_name")
    if re.search(r"last name|surname|family name", text):
        return contact.get("last_name")
    if re.search(r"full name|^name$|your name|^name ", text):
        return contact.get("full_name")
    if re.search(r"\be-?mail\b", text):
        return contact.get("email")
    if re.search(r"phone|mobile|contact number|telephone", text):
        return contact.get("phone")
    if re.search(r"country", text):
        return contact.get("country")
    if re.search(r"\bstate\b|province|region", text):
        return contact.get("state")
    if re.search(r"postcode|postal code|zip", text):
        return contact.get("postcode")
    if re.search(r"\baddress\b|street", text):
        value = contact.get("address") or contact.get("mailing_address")
        if not value:
            # A real place, never an invented street line. City + country stays
            # clean inside place-picker widgets that re-render the region.
            parts = [contact.get("city") or contact.get("state"), contact.get("country")]
            value = ", ".join(part for part in parts if part)
        return value or None
    return None


def is_optional_by_design(label: str) -> bool:
    text = _norm(label)
    return any(token in text for token in SKIP_LABELS)


# --------------------------------------------------------------------------
# page helpers
LABEL_JS = r"""
el => {
    const out = [];
    const noise = /SVGs? not supported by this browser/gi;
    const push = (value) => {
        const text = (value || '').replace(noise, ' ').replace(/\s+/g, ' ').trim();
        if (text && !out.includes(text)) out.push(text);
    };
    if (el.labels) { for (const l of el.labels) push(l.innerText); }
    const labelled = el.getAttribute('aria-labelledby');
    if (labelled) {
        for (const id of labelled.split(/\\s+/)) {
            const node = document.getElementById(id);
            if (node) push(node.innerText);
        }
    }
    push(el.getAttribute('aria-label'));
    push(el.getAttribute('title'));
    const placeholder = el.getAttribute('placeholder');
    if (placeholder && !/^search/i.test(placeholder)) push(placeholder);
    if (!out.length) {
        // Nearest wrapper that holds this control and nothing else, so one
        // field never inherits its neighbour's question text.
        let node = el.parentElement;
        for (let depth = 0; node && depth < 5; depth += 1, node = node.parentElement) {
            const controls = node.querySelectorAll(
                'input:not([type=hidden]), textarea, select');
            if (controls.length > 1) break;
            const clone = node.cloneNode(true);
            clone.querySelectorAll('input, textarea, select, button, option, script, style')
                 .forEach((child) => child.remove());
            const text = (clone.innerText || '').replace(/\s+/g, ' ').trim();
            if (text) { push(text); break; }
        }
    }
    return out.join(' | ').slice(0, 200);
}
"""


FIELD_INFO_JS = r"""
el => {
    const labelFor = %s;
    return {
        label: labelFor(el),
        tag: el.tagName.toLowerCase(),
        type: (el.getAttribute('type') || '').toLowerCase(),
        id: el.id || '',
        name: el.getAttribute('name') || '',
        required: !!el.required || el.getAttribute('aria-required') === 'true',
        aria_hidden: el.getAttribute('aria-hidden') === 'true',
        value: (el.value || '').trim().slice(0, 80),
        visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length),
        accept: el.getAttribute('accept') || '',
    };
}
""" % LABEL_JS


def _field_info(element) -> dict[str, Any]:
    return element.evaluate(FIELD_INFO_JS)


def _fillable_fields(page) -> list[tuple[Any, dict[str, Any]]]:
    """Visible controls a person could actually type into.

    Composite widgets (Workable's address box) keep hidden sub-inputs marked
    ``aria-hidden`` and ``tabindex=-1``; driving those corrupts the widget, so
    they are left alone.
    """
    out: list[tuple[Any, dict[str, Any]]] = []
    for element in page.query_selector_all("input, textarea, select"):
        try:
            info = _field_info(element)
        except Exception:  # noqa: BLE001 - element detached while reading
            continue
        if info["type"] in {"hidden", "submit", "button", "search", "checkbox",
                            "radio", "file"}:
            continue
        if not info["visible"] or info["aria_hidden"]:
            continue
        out.append((element, info))
    return out


def _set_value(element, info: dict[str, Any], value: str) -> bool:
    try:
        if info["tag"] == "select":
            options = element.evaluate(
                "el => [...el.options].map(o => ({value: o.value, text: o.textContent}))")
            wanted = _norm(value)
            for option in options:
                text = _norm(option["text"])
                if text == wanted or text.startswith(wanted) or wanted in text:
                    element.select_option(value=option["value"])
                    return True
            return False
        # Some widgets pre-fill a guess (Workable seeds the address box from
        # geolocation, and can land it a second after the form opens), so a
        # plain fill appends instead of replacing. Clear, type, verify, retry.
        for attempt in range(3):
            try:
                element.click()
                element.press("Control+a")
                element.press("Delete")
                element.type(value, delay=15)
            except Exception:  # noqa: BLE001 - fall back to a plain fill
                element.fill(value)
            try:
                if _norm(element.input_value()) == _norm(value):
                    return True
            except Exception:  # noqa: BLE001 - detached or masked field
                return True
            element.page.wait_for_timeout(700)
        return False
    except Exception:  # noqa: BLE001 - one field must not abort the form
        return False


def _visible_count(page, selector: str) -> int:
    try:
        locator = page.locator(selector)
        total = 0
        for index in range(min(locator.count(), 40)):
            if locator.nth(index).is_visible():
                total += 1
        return total
    except Exception:  # noqa: BLE001
        return 0


def _dismiss_overlays(page) -> None:
    """Cookie banners and consent walls sit on top of the real form.

    Matching is exact: a substring match on ``ok`` would hit "Cookies settings"
    and open the consent dialog instead of closing it.
    """
    for text in COOKIE_BUTTONS:
        try:
            button = page.get_by_role("button", name=text, exact=True)
            if button.count() and button.first.is_visible():
                button.first.click(timeout=2500)
                page.wait_for_timeout(700)
                return
        except Exception:  # noqa: BLE001
            continue
    try:
        clicked = page.evaluate(r"""
            (labels) => {
                const wanted = labels.map((l) => l.toLowerCase());
                const nodes = [...document.querySelectorAll('button, [role="button"], a')];
                for (const node of nodes) {
                    const text = (node.innerText || '').replace(/\s+/g, ' ').trim().toLowerCase();
                    if (!wanted.includes(text)) continue;
                    if (!node.getBoundingClientRect().width) continue;
                    node.click();
                    return text;
                }
                return '';
            }
        """, list(COOKIE_BUTTONS))
        if clicked:
            page.wait_for_timeout(700)
    except Exception:  # noqa: BLE001
        pass


def _open_form(page) -> None:
    """Open the application form when it sits behind an Apply button."""
    if _fillable_fields(page):
        return
    for role in ("button", "link"):
        for text in OPEN_FORM_BUTTONS:
            try:
                control = page.get_by_role(role, name=text, exact=False)
                if control.count() and control.first.is_visible():
                    control.first.click(timeout=4000)
                    page.wait_for_timeout(2500)
                    _dismiss_overlays(page)
                    if _fillable_fields(page):
                        return
            except Exception:  # noqa: BLE001
                continue
    for href in ('a[href$="/apply"]', 'a[href*="/apply?"]', 'a[href*="/apply/"]'):
        try:
            link = page.locator(href).first
            if link.count() and link.is_visible():
                link.click(timeout=4000)
                page.wait_for_timeout(3000)
                _dismiss_overlays(page)
                return
        except Exception:  # noqa: BLE001
            continue


def _captcha_visible(page) -> str | None:
    for selector in CAPTCHA_MARKERS:
        try:
            locator = page.locator(selector)
            for index in range(min(locator.count(), 4)):
                if locator.nth(index).is_visible():
                    return selector
        except Exception:  # noqa: BLE001
            continue
    return None


def _form_unavailable(page) -> str | None:
    """The board answered with a verification wall instead of the form."""
    try:
        body = _norm(page.evaluate("() => document.body ? document.body.innerText : ''"))
    except Exception:  # noqa: BLE001
        return None
    for phrase in ("verification required", "slide right to secure your access",
                   "an error occurred, please try again later",
                   "unusual activity from your device"):
        if phrase in body:
            return phrase
    return None


def _submit_error(page) -> str | None:
    """A visible form error the employer's page shows instead of a confirmation."""
    try:
        body = _norm(page.evaluate("() => document.body ? document.body.innerText : ''"))
    except Exception:  # noqa: BLE001
        return None
    for phrase in SUBMIT_ERROR_TEXT:
        if phrase in body:
            return phrase
    return None


def _human_check(page) -> str | None:
    """A human-verification widget the candidate has to tick by hand.

    It is never clicked, solved or tricked: the attempt stops here so the
    candidate can finish the last step themselves.
    """
    for selector in CAPTCHA_MARKERS:
        try:
            locator = page.locator(selector)
            for index in range(min(locator.count(), 4)):
                if locator.nth(index).is_visible():
                    return "captcha"
        except Exception:  # noqa: BLE001
            continue
    # Workable keeps an empty, zero-height Turnstile placeholder until the
    # submit click; a rendered widget has real height.
    try:
        widget = page.locator("[class*=turnstile]").first
        if widget.count():
            box = widget.bounding_box()
            if box and box.get("height", 0) >= 40 and box.get("width", 0) >= 100:
                return "turnstile"
    except Exception:  # noqa: BLE001
        pass
    try:
        body = _norm(page.evaluate("() => document.body ? document.body.innerText : ''"))
    except Exception:  # noqa: BLE001
        return None
    for phrase in HUMAN_CHECK_TEXT:
        if phrase in body:
            return phrase
    return None


def _confirmation(page) -> str | None:
    try:
        url = str(page.url or "")
        if re.search(r"/(confirmation|applied|success)(/|$|\?)", url, re.IGNORECASE):
            return "confirmation page"
        body = _norm(page.evaluate("() => document.body ? document.body.innerText : ''"))
    except Exception:  # noqa: BLE001
        return None
    for phrase in CONFIRM_PHRASES:
        if phrase in body:
            return phrase
    return None


def _wait_for_result(page, timeout_ms: int = 45000) -> tuple[str, str | None]:
    """Wait for a confirmation, an emailed-code prompt, or nothing."""
    waited = 0
    while waited < timeout_ms:
        phrase = _confirmation(page)
        if phrase:
            return "confirmed", phrase
        if _security_code_fields(page):
            return "code", None
        if _captcha_visible(page) or _human_check(page):
            return "captcha", None
        page.wait_for_timeout(500)
        waited += 500
    return "none", None


def _wait_for_confirmation(page, timeout_ms: int = 45000) -> str | None:
    """Wait only for the employer's confirmation, ignoring lingering form fields."""
    waited = 0
    while waited < timeout_ms:
        phrase = _confirmation(page)
        if phrase:
            return phrase
        page.wait_for_timeout(500)
        waited += 500
    return None


def _security_code_fields(page) -> list[Any]:
    """The employer's 'security code' boxes, when the form asks for one."""
    try:
        body = _norm(page.evaluate("() => document.body ? document.body.innerText : ''"))
    except Exception:  # noqa: BLE001
        return []
    if "security code" not in body and "verification code" not in body:
        return []
    fields = []
    boxes = page.locator('[id^="security-input-"]')
    for index in range(boxes.count()):
        try:
            if boxes.nth(index).is_visible():
                fields.append(boxes.nth(index))
        except Exception:  # noqa: BLE001
            continue
    if fields:
        return fields
    single = page.locator('input[maxlength="1"]')
    for index in range(min(single.count(), 12)):
        try:
            if single.nth(index).is_visible():
                fields.append(single.nth(index))
        except Exception:  # noqa: BLE001
            continue
    return fields


def _enter_security_code(page, code: str) -> bool:
    fields = _security_code_fields(page)
    if not fields:
        return False
    for index, character in enumerate(code.strip()):
        target = fields[index] if index < len(fields) else fields[-1]
        try:
            target.click()
            target.fill(character)
        except Exception:  # noqa: BLE001 - one box must not abort the code
            return False
        page.wait_for_timeout(80)
    return True


def _screenshot(page, audit_dir: Path | str | None, name: str) -> str | None:
    if audit_dir is None:
        return None
    try:
        audit_dir = Path(audit_dir)
        audit_dir.mkdir(parents=True, exist_ok=True)
        path = audit_dir / f"{name}.png"
        page.screenshot(path=str(path), full_page=False)
        return str(path)
    except Exception:  # noqa: BLE001 - a screenshot must never fail the run
        return None


def _save_audit(audit_dir: Path | str | None, payload: dict[str, Any]) -> None:
    if audit_dir is None:
        return
    try:
        audit_dir = Path(audit_dir)
        audit_dir.mkdir(parents=True, exist_ok=True)
        (audit_dir / "form.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------
# radio + checkbox groups
def _groups(page, kind: str) -> list[dict[str, Any]]:
    """Radio button or checkbox groups with a real question label.

    Boards put the question in a heading above the options, so the label is
    found by walking up from the control and subtracting the option texts.
    """
    raw = page.evaluate(r"""
        (kind) => {
            const NOISE = /SVGs? not supported by this browser/gi;
            const clean = (text) => (text || '').replace(NOISE, ' ')
                .replace(/\s+/g, ' ').trim();

            const optionText = (el) => {
                const labels = el.labels ? [...el.labels] : [];
                if (labels.length) return clean(labels.map((l) => l.innerText).join(' '));
                const wrap = el.closest('label');
                if (wrap) return clean(wrap.innerText);
                return clean(el.getAttribute('aria-label') || el.value || '');
            };

            const usable = (text, options, everyOption) => {
                const value = clean(text).replace(/^[\s*•\-:]+/, '').trim();
                if (value.length < 4) return '';
                if (/^choose file/i.test(value)) return '';
                for (const option of [...options, ...everyOption]) {
                    if (option && (option === value || option.includes(value))) return '';
                }
                return value.slice(0, 200);
            };

            const questionFor = (el, options, everyOption) => {
                let node = el.closest('label') || el.parentElement;
                for (let depth = 0; node && depth < 6; depth += 1, node = node.parentElement) {
                    // A heading that sits just above the option list.
                    let sibling = node.previousElementSibling;
                    while (sibling) {
                        const text = usable(sibling.innerText, options, everyOption);
                        if (text) return text;
                        sibling = sibling.previousElementSibling;
                    }
                    const parent = node.parentElement;
                    if (parent) {
                        for (const candidate of parent.querySelectorAll(
                            'legend, [class*=label], [class*=question], h2, h3, h4, p')) {
                            const text = usable(candidate.innerText, options, everyOption);
                            if (text) return text;
                        }
                    }
                }
                return '';
            };

            const everyOption = [...document.querySelectorAll(
                'input[type="radio"], input[type="checkbox"]')].map(optionText)
                .filter((text) => text && text.length < 80);

            const elements = [...document.querySelectorAll(`input[type="${kind}"]`)]
                .filter((el) => {
                    const rect = el.getBoundingClientRect();
                    return rect.width || rect.height;
                });
            const byGroup = new Map();
            for (const el of elements) {
                const key = el.name || el.id;
                if (!key) continue;
                if (!byGroup.has(key)) byGroup.set(key, []);
                byGroup.get(key).push(el);
            }
            const out = [];
            for (const [key, group] of byGroup) {
                const options = group.map((el) => ({text: optionText(el),
                                                    checked: el.checked}));
                out.push({
                    name: key,
                    question: questionFor(group[0], options.map((o) => o.text), everyOption),
                    options: options.map((o, index) => ({...o, index})),
                    required: group.some((el) => !!el.required),
                });
            }
            return out;
        }
    """, kind)
    return raw or []


def _option_locator(page, kind: str, group_name: str, option_index: int):
    locator = page.locator(f'input[type="{kind}"][name="{group_name}"]')
    if locator.count() <= option_index:
        return None
    return locator.nth(option_index)


CERT_QUESTION = re.compile(r"certif|credential|licen[cs]e", re.I)
# Words that appear in almost every certification name and carry no identity.
CERT_STOPWORDS = {
    "certified", "certification", "certificate", "professional", "program",
    "the", "of", "in", "and", "for", "level", "exam",
}


def _cert_tokens(text: str) -> set[str]:
    return {
        token for token in re.findall(r"[a-z0-9+#.]{2,}", (text or "").lower())
        if token not in CERT_STOPWORDS
    }


def _cert_acronyms(cert: str) -> set[str]:
    return {_norm(match.group(1)) for match in re.finditer(r"\(([^)]{2,14})\)", cert or "")}


def certification_matches(option_text: str, certifications) -> bool:
    """True only when the form option names a certification the candidate holds.

    Matching is deliberately narrow: the full name, its bracketed acronym, or at
    least two meaningful words from the name. A single generic word ("security")
    never matches, and a certification the candidate does not hold ("OSCP") is
    never ticked just because it is offered.
    """
    option = _norm(option_text)
    if len(option) < 2:
        return False
    option_tokens = _cert_tokens(option_text)
    for cert in certifications or ():
        name = _norm(cert)
        if not name:
            continue
        if option == name or option in _cert_acronyms(cert):
            return True
        if len(option_tokens) >= 2 and option_tokens <= _cert_tokens(cert):
            return True
    return False


def _handle_groups(page, outcome: FormOutcome, *, certifications=()) -> None:
    reported: set[str] = set()
    for kind in ("radio", "checkbox"):
        for group in _groups(page, kind):
            question = group["question"] or group["name"]
            options = group["options"]
            if any(option["checked"] for option in options):
                continue
            choice = None
            if kind == "radio":
                if DECLINE_OPTION.search(question) or is_optional_by_design(question) or \
                        re.search(r"gender|race|ethnicity|veteran|disability", question, re.I):
                    choice = next((i for i, option in enumerate(options)
                                   if DECLINE_OPTION.search(option["text"])), None)
                if choice is None:
                    wanted = answer_for(question, {}, {})
                    if wanted:
                        choice = next((i for i, option in enumerate(options)
                                       if _norm(option["text"]) == _norm(wanted)), None)
            else:
                if certifications and CERT_QUESTION.search(question):
                    # "Which of the following do you have?" — tick only the ones
                    # that are actually held; anything else stays unticked.
                    chosen = [index for index, option in enumerate(options)
                              if certification_matches(option["text"], certifications)]
                    if chosen:
                        for index in chosen:
                            target = _option_locator(page, kind, group["name"], index)
                            if target is None:
                                continue
                            try:
                                target.check(timeout=4000)
                                outcome.filled.append(
                                    f"{question[:60]}: {options[index]['text'][:40]}")
                            except Exception:  # noqa: BLE001
                                if group["required"]:
                                    _note_unanswered(outcome, question)
                        continue
                if re.search(r"consent|privacy|terms|acknowledge|declare|confirm", question, re.I):
                    choice = next((i for i, option in enumerate(options)
                                   if CONSENT_OPTION.search(option["text"])), None)
                elif re.search(r"gender|race|ethnicity|veteran|disability", question, re.I):
                    choice = next((i for i, option in enumerate(options)
                                   if DECLINE_OPTION.search(option["text"])), None)
            if choice is None:
                key = _norm(question)
                if group["required"] and key not in reported:
                    reported.add(key)
                    outcome.unanswered.append(question)
                continue
            target = _option_locator(page, kind, group["name"], choice)
            if target is None:
                continue
            try:
                target.check(timeout=4000)
                outcome.filled.append(question)
            except Exception:  # noqa: BLE001
                if group["required"]:
                    outcome.unanswered.append(question)


# --------------------------------------------------------------------------
# resume upload
def _file_kind(info: dict[str, Any]) -> str:
    """What a file input is for: the resume, a photo, or something else."""
    text = _norm(" ".join(str(info.get(key, "")) for key in ("label", "name", "id", "accept")))
    if re.search(r"resume|cv\b|curriculum", text):
        return "resume"
    if re.search(r"photo|avatar|picture|profile image|headshot", text) or "image/" in text:
        return "photo"
    return "other"


def _upload_resume(page, resume: Path | None, outcome: FormOutcome) -> None:
    """Attach the resume to the resume input, never to the photo input.

    Workable puts an optional profile-photo upload before the resume, and a PDF
    in the photo box fails validation on submit, so the choice is explicit.
    """
    if resume is None:
        return
    uploads: list[tuple[Any, dict[str, Any]]] = []
    for element in page.query_selector_all('input[type="file"]'):
        try:
            info = _field_info(element)
        except Exception:  # noqa: BLE001
            continue
        uploads.append((element, info))
    if not uploads:
        return

    resumes = [item for item in uploads if _file_kind(item[1]) == "resume"]
    others = [item for item in uploads if _file_kind(item[1]) == "other"]
    chosen = (resumes or others or [None])[0]
    if chosen is None:
        outcome.unanswered.append("resume upload: only a photo input was found")
        return

    element, info = chosen
    try:
        element.set_input_files(str(resume))
        page.wait_for_timeout(3500)
        attached = element.evaluate("el => (el.files ? el.files.length : 0)")
        shown = element.evaluate(
            "el => !!(el.offsetWidth || el.offsetHeight) || "
            "(el.closest('div') ? !!el.closest('div').innerText.trim() : false)")
        if not attached and shown:
            outcome.unanswered.append("resume upload did not attach a file")
            return
        outcome.filled.append(f"resume ({info['label'][:60] or info['name'] or 'file input'})")
    except Exception as exc:  # noqa: BLE001
        outcome.unanswered.append(f"resume upload failed: {type(exc).__name__}")


# --------------------------------------------------------------------------
# providers
def _note_unanswered(outcome: FormOutcome, label: str) -> None:
    text = label[:70] or "required field"
    if text not in outcome.unanswered:
        outcome.unanswered.append(text)


def _is_address_field(info: dict[str, Any]) -> bool:
    text = _norm(f"{info.get('label', '')} {info.get('name', '')} {info.get('id', '')}")
    return bool(re.search(r"\baddress\b", text))


def _fill_standard(page, contact, answers, outcome) -> None:
    """Every visible text control that has a real label."""
    for element, info in _fillable_fields(page):
        if info["value"] and not _is_address_field(info):
            continue
        label = info["label"] or info["name"] or info["id"]
        if is_optional_by_design(label):
            continue
        value = answer_for(label, contact, answers)
        if value:
            if _set_value(element, info, value):
                outcome.filled.append(label[:70])
            continue
        if info["required"]:
            _note_unanswered(outcome, label)


def _fill_custom_questions(page, contact, answers, outcome, *,
                           prefix_id: str | None = None) -> None:
    """Fill only custom questions, leaving the standard fields to the adapter."""
    for element, info in _fillable_fields(page):
        if info["value"]:
            continue
        if prefix_id and info["id"] and not info["id"].startswith(prefix_id):
            if info["id"] in {"first_name", "last_name", "email", "country", "phone",
                              "resume"}:
                continue
        label = info["label"] or info["name"] or info["id"]
        if is_optional_by_design(label):
            continue
        value = answer_for(label, contact, answers)
        if value:
            if _set_value(element, info, value):
                outcome.filled.append(label[:70])
            continue
        if info["required"]:
            _note_unanswered(outcome, label)


def _select_country(page, contact, outcome) -> None:
    from_value = contact.get("country")
    if not from_value:
        return
    for element, info in _fillable_fields(page):
        text = _norm(info["label"] + " " + info["name"] + " " + info["id"])
        if not re.search(r"country|nation", text) or info["value"]:
            continue
        if info["tag"] == "select":
            if _set_value(element, info, from_value):
                outcome.filled.append("country")
            continue
        try:
            element.click()
            element.fill(from_value)
            page.wait_for_timeout(900)
            options = page.locator('[role="option"], [class*=option], .select__option')
            for index in range(min(options.count(), 12)):
                if _norm(options.nth(index).inner_text()).startswith(_norm(from_value)):
                    options.nth(index).click()
                    outcome.filled.append("country")
                    return
            page.keyboard.press("ArrowDown")
            page.keyboard.press("Enter")
            outcome.filled.append("country")
        except Exception:  # noqa: BLE001 - a country widget is optional
            continue


def _fill_greenhouse(page, contact, answers, resume, outcome,
                     certifications=()) -> None:
    page.wait_for_selector("#first_name", timeout=45000)
    standard = (("#first_name", "first_name"), ("#last_name", "last_name"),
                ("#email", "email"))
    for selector, key in standard:
        value = contact.get(key)
        if value and page.locator(selector).count():
            page.fill(selector, value)
            outcome.filled.append(selector)

    if contact.get("country") and page.locator("#country").count():
        page.click("#country")
        page.type("#country", contact["country"], delay=60)
        page.wait_for_timeout(600)
        chosen = False
        options = page.locator("[class*=select__menu] [role=option]")
        for index in range(options.count()):
            try:
                text = _norm(options.nth(index).inner_text())
            except Exception:  # noqa: BLE001 - menu re-rendered
                continue
            if text.startswith(_norm(contact["country"])):
                options.nth(index).click()
                chosen = True
                break
        if not chosen:
            page.keyboard.press("Enter")
        page.wait_for_timeout(400)
        control = page.evaluate(
            "() => {const c = document.querySelector('#country');"
            " return c && c.closest('.select__control') ? c.closest('.select__control').innerText : '';}")
        if not _norm(control):
            outcome.unanswered.append("country")
        else:
            outcome.filled.append("country")

    if contact.get("phone") and page.locator("#phone").count():
        page.fill("#phone", contact["phone"])
        outcome.filled.append("phone")

    _upload_resume(page, resume, outcome)
    _fill_custom_questions(page, contact, answers, outcome, prefix_id="question_")
    _handle_groups(page, outcome, certifications=certifications)


def _fill_lever(page, contact, answers, resume, outcome,
                certifications=()) -> None:
    page.wait_for_selector('input[name="name"]', timeout=45000)
    for name, key in (("name", "full_name"), ("email", "email"), ("phone", "phone")):
        value = contact.get(key)
        if value and page.locator(f'input[name="{name}"]').count():
            page.fill(f'input[name="{name}"]', value)
            outcome.filled.append(name)

    if contact.get("city") and page.locator("#location-input").count():
        try:
            page.click("#location-input")
            page.type("#location-input", contact["city"], delay=70)
            page.wait_for_timeout(1200)
            page.keyboard.press("ArrowDown")
            page.keyboard.press("Enter")
            outcome.filled.append("location")
        except Exception:  # noqa: BLE001 - location is optional on Lever
            pass

    links = {"urls[LinkedIn]": "linkedin", "urls[GitHub]": "github",
             "urls[Portfolio]": "portfolio", "urls[Twitter]": "twitter"}
    for name, key in links.items():
        value = contact.get(key) or answers.get(key)
        if value and page.locator(f'input[name="{name}"]').count():
            page.fill(f'input[name="{name}"]', value)
            outcome.filled.append(name)

    _upload_resume(page, resume, outcome)
    _fill_custom_questions(page, contact, answers, outcome)
    _handle_groups(page, outcome, certifications=certifications)


def _fill_ashby(page, contact, answers, resume, outcome,
                certifications=()) -> None:
    _open_form(page)
    _fill_standard(page, contact, answers, outcome)
    _select_country(page, contact, outcome)
    _upload_resume(page, resume, outcome)
    _handle_groups(page, outcome, certifications=certifications)


def _fill_generic(page, contact, answers, resume, outcome,
                  certifications=()) -> None:
    """Any other public board: open the form, then fill by real labels."""
    _dismiss_overlays(page)
    _open_form(page)
    page.wait_for_timeout(800)
    _fill_standard(page, contact, answers, outcome)
    _select_country(page, contact, outcome)
    _upload_resume(page, resume, outcome)
    _handle_groups(page, outcome, certifications=certifications)


ADAPTERS = {
    "greenhouse": _fill_greenhouse,
    "lever": _fill_lever,
    "ashby": _fill_ashby,
}


def _submit_click(page) -> bool:
    candidates = (
        'button[type="submit"]',
        'button:has-text("Submit application")',
        'button:has-text("SUBMIT APPLICATION")',
        'button:has-text("Send application")',
        'button:has-text("Apply now")',
        'button:has-text("Submit")',
        'input[type="submit"]',
    )
    for selector in candidates:
        locator = page.locator(selector)
        for index in range(min(locator.count(), 4)):
            button = locator.nth(index)
            try:
                if button.is_visible() and button.is_enabled():
                    button.click()
                    return True
            except Exception:  # noqa: BLE001
                continue
    return False


# --------------------------------------------------------------------------
# entry point
def fill_and_maybe_submit(url: str, *, contact: dict[str, str],
                          answers: dict[str, str], resume: Path | None,
                          submit: bool = False, headless: bool = True,
                          audit_dir: Path | None = None,
                          timeout_ms: int = 45000,
                          code_fetcher: Any | None = None,
                          profile_dir: Path | str | None = None,
                          handoff_seconds: int = 0,
                          certifications=()) -> FormOutcome:
    """Open a public form, fill it, optionally submit it.

    ``profile_dir`` reuses one real Chrome profile instead of a throwaway
    browser. That is not a captcha trick: a profile with ordinary history and
    cookies simply looks like the person it belongs to, so Cloudflare's score
    stops escalating to a visible challenge.

    ``handoff_seconds`` is the honest last step: the browser opens visibly, the
    form is filled and submitted, and the candidate ticks the human-verification
    box themselves. The run then waits for the employer's confirmation.
    """
    provider = detect_provider(url)
    target = apply_url(url, provider)
    outcome = FormOutcome(provider=provider or "unknown", url=target, status="failed")
    if provider not in SUPPORTED:
        outcome.reason = f"no public form adapter for {url}"
        return outcome

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        outcome.reason = "playwright is not installed"
        return outcome

    manager = None
    browser = None
    context = None
    if handoff_seconds > 0:
        headless = False            # a hand-off needs a window the person can see
    try:
        manager = sync_playwright().start()
        if profile_dir is not None:
            profile_path = Path(profile_dir)
            profile_path.mkdir(parents=True, exist_ok=True)
            context = manager.chromium.launch_persistent_context(
                str(profile_path), channel="chrome", headless=headless,
                locale="en-IN", timezone_id="Asia/Kolkata",
                viewport={"width": 1280, "height": 1600}, user_agent=CHROME_UA,
            )
            page = context.pages[0] if context.pages else context.new_page()
        else:
            try:
                browser = manager.chromium.launch(channel="chrome", headless=headless)
            except Exception:  # noqa: BLE001 - fall back to the bundled browser
                browser = manager.chromium.launch(headless=headless)
            context = browser.new_context(
                user_agent=CHROME_UA, locale="en-IN", timezone_id="Asia/Kolkata",
                viewport={"width": 1280, "height": 1600},
            )
            page = context.new_page()
        page.set_default_timeout(timeout_ms)
        response = None
        for attempt in range(2):
            try:
                response = page.goto(target, wait_until="domcontentloaded")
                break
            except Exception:  # noqa: BLE001 - one slow load gets a retry
                if attempt:
                    raise
                page.wait_for_timeout(800)
        if response is not None and response.status >= 400:
            outcome.status = "blocked"
            outcome.reason = f"posting returned HTTP {response.status}"
            return outcome
        page.wait_for_timeout(1500)
        body_head = _norm(page.evaluate(
            "() => document.body ? document.body.innerText.slice(0, 3000) : ''"))
        for marker in CLOSED_MARKERS:
            if marker in body_head:
                outcome.status = "closed"
                outcome.reason = f"posting closed: {marker}"
                _save_audit(audit_dir, outcome.to_dict())
                return outcome

        _dismiss_overlays(page)
        if not _fillable_fields(page):
            _open_form(page)
            # Single-page apps (SmartRecruiters oneclick-ui) paint the form a few
            # seconds after the document, so give the fields time to appear.
            for _ in range(20):
                if _fillable_fields(page):
                    break
                page.wait_for_timeout(500)
                _dismiss_overlays(page)
        if not _fillable_fields(page):
            unavailable = _form_unavailable(page)
            if unavailable:
                outcome.status = "blocked"
                outcome.reason = ("the board shows a verification wall instead of the form "
                                  f"({unavailable}); open this link by hand")
                outcome.screenshots.append(_screenshot(page, audit_dir, "unavailable") or "")
                _save_audit(audit_dir, outcome.to_dict())
                return outcome
        adapter = ADAPTERS.get(provider, _fill_generic)
        adapter(page, contact, answers, resume, outcome,
                certifications=certifications)

        if not outcome.filled and not outcome.unanswered:
            unavailable = _form_unavailable(page) or "no form fields appeared"
            outcome.status = "blocked"
            outcome.reason = ("the form did not load "
                              f"({unavailable}); open this link by hand")
            outcome.screenshots.append(_screenshot(page, audit_dir, "unavailable") or "")
            _save_audit(audit_dir, outcome.to_dict())
            return outcome

        human = _human_check(page) if handoff_seconds <= 0 else None
        if human:
            outcome.status = "blocked"
            outcome.reason = ("human verification must be ticked by hand "
                              f"({human}); the form was not submitted")
            outcome.screenshots.append(_screenshot(page, audit_dir, "human-check") or "")
            _save_audit(audit_dir, outcome.to_dict())
            return outcome

        if outcome.unanswered:
            outcome.status = "blocked"
            outcome.reason = ("form wants an answer the candidate has not supplied: "
                              + "; ".join(dict.fromkeys(outcome.unanswered))[:300])
            outcome.screenshots.append(_screenshot(page, audit_dir, "blocked") or "")
            _save_audit(audit_dir, outcome.to_dict())
            return outcome

        before = _screenshot(page, audit_dir, "before-submit")
        if before:
            outcome.screenshots.append(before)
        if not submit:
            outcome.status = "filled"
            outcome.reason = "form filled; submit was not requested"
            _save_audit(audit_dir, outcome.to_dict())
            return outcome

        human = _human_check(page) if handoff_seconds <= 0 else None
        if human:
            outcome.status = "blocked"
            outcome.reason = ("human verification (Cloudflare Turnstile) must be ticked by hand; "
                              "the form was filled but not submitted")
            outcome.screenshots.append(_screenshot(page, audit_dir, "human-check") or "")
            _save_audit(audit_dir, outcome.to_dict())
            return outcome

        if not _submit_click(page):
            outcome.status = "blocked"
            outcome.reason = "submit button not found"
            _save_audit(audit_dir, outcome.to_dict())
            return outcome

        page.wait_for_timeout(1500)
        confirmation: str | None = None
        state, value = _wait_for_result(page, timeout_ms=45000)
        if state == "code":
            # Some employers email an 8-character code before accepting the form.
            code = None
            if code_fetcher is not None:
                try:
                    code = code_fetcher()
                except Exception:  # noqa: BLE001 - report, never crash the run
                    code = None
            if code and _enter_security_code(page, code) and _submit_click(page):
                page.wait_for_timeout(1500)
                confirmation = _wait_for_confirmation(page, timeout_ms=45000)
                if not confirmation:
                    outcome.reason = "security code entered but no confirmation appeared"
            elif code:
                outcome.reason = "security code entered but resubmit failed"
            else:
                outcome.reason = ("employer asked for an emailed security code; "
                                  "no code arrived in the connected Gmail inbox")
        elif state == "confirmed":
            confirmation = value
        elif state == "captcha":
            outcome.reason = "captcha challenge appeared; not bypassed"
        try:
            outcome.final_url = str(page.url or "")
        except Exception:  # noqa: BLE001
            outcome.final_url = ""
        after = _screenshot(page, audit_dir, "after-submit")
        if after:
            outcome.screenshots.append(after)

        if not confirmation and handoff_seconds > 0:
            import sys

            sys.stderr.write(
                "\n  Browser khula hai: 'Verify you are human' tick karke Submit dabao. "
                f"Main {handoff_seconds}s tak confirmation ka intezaar kar raha hoon...\n")
            sys.stderr.flush()
            confirmation = _wait_for_confirmation(page, timeout_ms=handoff_seconds * 1000)

        human = None if confirmation else _human_check(page)
        if human and not confirmation:
            # Cloudflare Turnstile arrives only after the click on some boards.
            outcome.status = "blocked"
            outcome.reason = ("human verification (Cloudflare Turnstile) must be ticked by hand; "
                              "the form was filled but not submitted")
        elif state == "captcha" and not confirmation:
            outcome.status = "blocked"
            outcome.reason = "captcha challenge appeared; not bypassed"
        elif confirmation:
            outcome.status = "submitted"
            outcome.confirmation = confirmation
        else:
            outcome.status = "blocked"
            error = _submit_error(page)
            if error:
                outcome.reason = f"form rejected the submission: {error}"
            else:
                outcome.reason = outcome.reason or "submit clicked but no confirmation appeared"
        _save_audit(audit_dir, outcome.to_dict())
        return outcome
    except Exception as exc:  # noqa: BLE001 - network/browser failures are reported, not raised
        outcome.status = "failed"
        outcome.reason = f"{type(exc).__name__}: {str(exc)[:300]}"
        _save_audit(audit_dir, outcome.to_dict())
        return outcome
    finally:
        try:
            if context is not None:
                context.close()
            elif browser is not None:
                browser.close()
        finally:
            if manager is not None:
                manager.stop()

"""Fill and submit public ATS application forms with Playwright.

Only forms a candidate can reach without an account are handled:

* Greenhouse job boards (``job-boards.greenhouse.io``, ``boards.greenhouse.io``)
* Lever postings (``jobs.lever.co/.../apply``)
* Ashby job boards (``jobs.ashbyhq.com``), best effort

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
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

GREENHOUSE_HOSTS = ("job-boards.greenhouse.io", "boards.greenhouse.io")
LEVER_HOSTS = ("jobs.lever.co",)
ASHBY_HOSTS = ("jobs.ashbyhq.com",)
SUPPORTED = ("greenhouse", "lever", "ashby")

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
    'iframe[src*="recaptcha"][src*="bframe"]',
    'iframe[src*="hcaptcha"][title*="challenge" i]',
    "#challenge-stage",
    "div.h-captcha iframe",
)

CLOSED_MARKERS = (
    "job you are looking for is no longer open",
    "this job is no longer open",
    "no longer accepting applications",
    "this position has been filled",
    "this job has expired",
    "job posting has expired",
    "this posting is closed",
    "the job you requested could not be found",
)

FIELD_STOPWORDS = {"", "attach", "attach resume", "attach resume/cv", "enter manually",
                   "dropbox", "google drive", "search", "country"}


@dataclass
class FormOutcome:
    provider: str
    url: str
    status: str                     # submitted | filled | blocked | failed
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
    if host in GREENHOUSE_HOSTS:
        return "greenhouse"
    if host in LEVER_HOSTS:
        return "lever"
    if host in ASHBY_HOSTS:
        return "ashby"
    return None


def apply_url(url: str, provider: str | None = None) -> str:
    """The page that carries the form, not just the posting."""
    provider = provider or detect_provider(url)
    if provider == "lever" and not url.rstrip("/").endswith("/apply"):
        return url.rstrip("/") + "/apply"
    return url


# --------------------------------------------------------------------------
# truthful answers

def _norm(text: str) -> str:
    return " ".join((text or "").lower().replace("*", " ").split())


QUESTIONS = (
    # (answer key, label patterns)
    ("linkedin", (r"\blinkedin\b",)),
    ("github", (r"\bgithub\b",)),
    ("portfolio", (r"\bportfolio\b", r"personal website", r"\bwebsite\b")),
    ("current_company", (r"current company", r"present company", r"current employer")),
    ("current_ctc", (r"current ctc", r"current salary", r"current compensation")),
    ("expected_ctc", (r"expected ctc", r"expected salary", r"salary expectation")),
    ("notice_period", (r"notice period",)),
    ("city", (r"current location", r"current city", r"\bcity\b", r"where are you based")),
)

# Questions that are optional by law or by design; leaving them blank is correct.
SKIP_LABELS = ("gender", "veteran", "disability", "race", "ethnicity", "pronoun",
               "cover letter", "how did you hear", "referral", "consent", "privacy")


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
    if re.search(r"first name", text):
        return contact.get("first_name")
    if re.search(r"last name|surname|family name", text):
        return contact.get("last_name")
    if re.search(r"full name|^name$|your name", text):
        return contact.get("full_name")
    if re.search(r"\be-?mail\b", text):
        return contact.get("email")
    if re.search(r"phone|mobile|contact number", text):
        return contact.get("phone")
    if re.search(r"country", text):
        return contact.get("country")
    return None


def is_optional_by_design(label: str) -> bool:
    text = _norm(label)
    return any(token in text for token in SKIP_LABELS)


# --------------------------------------------------------------------------
# page helpers

def _field_info(element) -> dict[str, Any]:
    return element.evaluate("""el => {
        const labels = el.labels ? [...el.labels] : [];
        const label = (labels.map(l => l.innerText).join(' ').trim())
            || el.getAttribute('aria-label') || el.getAttribute('placeholder') || '';
        const holder = el.closest('.application-question, .field, li, .question');
        return {
            tag: el.tagName.toLowerCase(),
            type: (el.getAttribute('type') || '').toLowerCase(),
            id: el.id || '',
            name: el.getAttribute('name') || '',
            label: label.replace(/\\s+/g, ' ').trim().slice(0, 160),
            holder: holder ? holder.innerText.replace(/\\s+/g, ' ').trim().slice(0, 160) : '',
            required: !!el.required || el.getAttribute('aria-required') === 'true',
            value: (el.value || '').trim().slice(0, 80),
            visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length),
        };
    }""")


def _fillable_fields(page) -> list[tuple[Any, dict[str, Any]]]:
    out: list[tuple[Any, dict[str, Any]]] = []
    for element in page.query_selector_all("input, textarea, select"):
        try:
            info = _field_info(element)
        except Exception:  # noqa: BLE001 - element detached while reading
            continue
        if info["type"] in {"hidden", "submit", "button", "search", "checkbox", "radio"}:
            continue
        if not info["visible"]:
            continue
        out.append((element, info))
    return out


def _set_value(element, info: dict[str, Any], value: str) -> bool:
    try:
        if info["tag"] == "select":
            element.select_option(label=value)
        else:
            element.fill(value)
        return True
    except Exception:  # noqa: BLE001 - one field must not abort the form
        return False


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
        if _captcha_visible(page):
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
    # Generic one-character boxes used by other ATSs.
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
# providers

def _fill_greenhouse(page, contact, answers, resume, outcome) -> None:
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

    if resume is not None and page.locator("#resume").count():
        page.locator("#resume").set_input_files(str(resume))
        page.wait_for_timeout(3500)
        outcome.filled.append("resume")

    _fill_custom_questions(page, contact, answers, outcome, prefix_id="question_")


def _fill_lever(page, contact, answers, resume, outcome) -> None:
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

    if contact.get("linkedin") and page.locator('input[name="urls[LinkedIn]"]').count():
        page.fill('input[name="urls[LinkedIn]"]', contact["linkedin"])
        outcome.filled.append("LinkedIn")

    if resume is not None and page.locator('input[name="resume"]').count():
        page.locator('input[name="resume"]').set_input_files(str(resume))
        page.wait_for_timeout(4500)
        outcome.filled.append("resume")

    _fill_custom_questions(page, contact, answers, outcome)


def _fill_ashby(page, contact, answers, resume, outcome) -> None:
    # Ashby opens the form in a modal or at /application.
    for text in ("Apply for this job", "Apply"):
        button = page.get_by_role("button", name=text, exact=False)
        if button.count():
            try:
                button.first.click()
                break
            except Exception:  # noqa: BLE001
                continue
    page.wait_for_timeout(1500)
    _fill_custom_questions(page, contact, answers, outcome)
    if resume is not None:
        upload = page.locator('input[type="file"]')
        if upload.count():
            try:
                upload.first.set_input_files(str(resume))
                page.wait_for_timeout(3500)
                outcome.filled.append("resume")
            except Exception:  # noqa: BLE001
                pass


def _fill_custom_questions(page, contact, answers, outcome, *,
                           prefix_id: str | None = None) -> None:
    for element, info in _fillable_fields(page):
        if info["value"]:
            # An already-filled field (name, email, phone, ...) is not a question.
            continue
        label = info["label"] or info["holder"]
        if prefix_id and info["id"] and not info["id"].startswith(prefix_id):
            if info["id"] in {"first_name", "last_name", "email", "country", "phone", "resume"}:
                continue
        if is_optional_by_design(label):
            continue
        value = answer_for(label, contact, answers)
        if value:
            if _set_value(element, info, value):
                outcome.filled.append(label or info["id"] or info["name"] or info["tag"])
            continue
        if info["required"] and info["type"] != "file":
            outcome.unanswered.append(label or info["id"] or info["name"] or "required field")


def _submit_click(page) -> bool:
    candidates = (
        'button[type="submit"]',
        'button:has-text("Submit application")',
        'button:has-text("SUBMIT APPLICATION")',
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
                          code_fetcher: Any | None = None) -> FormOutcome:
    """Open a public form, fill it, optionally submit it.

    Returns a :class:`FormOutcome`; nothing is raised for a normal block (a
    captcha, an unknown required question, a page that no longer exists).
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
    try:
        manager = sync_playwright().start()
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
        page.wait_for_timeout(1200)
        body_head = _norm(page.evaluate("() => document.body ? document.body.innerText.slice(0, 3000) : ''"))
        for marker in CLOSED_MARKERS:
            if marker in body_head:
                outcome.status = "closed"
                outcome.reason = f"posting closed: {marker}"
                _save_audit(audit_dir, outcome.to_dict())
                return outcome

        adapter = {"greenhouse": _fill_greenhouse, "lever": _fill_lever,
                   "ashby": _fill_ashby}[provider]
        adapter(page, contact, answers, resume, outcome)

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

        if state == "captcha" and not confirmation:
            outcome.status = "blocked"
            outcome.reason = "captcha challenge appeared; not bypassed"
        elif confirmation:
            outcome.status = "submitted"
            outcome.confirmation = confirmation
        else:
            outcome.status = "blocked"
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
            if browser is not None:
                browser.close()
        finally:
            if manager is not None:
                manager.stop()

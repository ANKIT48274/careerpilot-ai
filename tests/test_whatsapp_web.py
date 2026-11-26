"""Local WhatsApp Web notifier: digest text and safe failure paths (offline)."""
from __future__ import annotations

import pytest

from careerpilot import whatsapp_web


class TestNumberHandling:
    def test_digits_strips_formatting(self):
        assert whatsapp_web.digits("+91 98765-43210") == "919876543210"

    def test_mask_hides_the_middle(self):
        masked = whatsapp_web.mask("919876543210")
        assert masked.startswith("+91")
        assert masked.endswith("3210")
        assert "0354" not in masked

    def test_missing_number_is_reported(self, monkeypatch, tmp_path):
        monkeypatch.delenv(whatsapp_web.NUMBER_FLAG, raising=False)
        monkeypatch.setattr(whatsapp_web, "PROFILE_ROOT", tmp_path / "wa")
        assert whatsapp_web.configured_number() == ""
        state = whatsapp_web.status()
        assert state["number_configured"] is False
        assert state["logged_in"] is False


class TestSendGuards:
    def test_send_requires_a_number(self, monkeypatch):
        monkeypatch.delenv(whatsapp_web.NUMBER_FLAG, raising=False)
        with pytest.raises(whatsapp_web.WhatsAppWebError, match="not set"):
            whatsapp_web.send_text("hello")

    def test_send_requires_a_saved_session(self, monkeypatch, tmp_path):
        monkeypatch.setenv(whatsapp_web.NUMBER_FLAG, "919876543210")
        monkeypatch.setattr(whatsapp_web, "PROFILE_ROOT", tmp_path / "wa")
        with pytest.raises(whatsapp_web.WhatsAppWebError, match="login"):
            whatsapp_web.send_text("hello")

    def test_empty_text_is_refused(self, monkeypatch, tmp_path):
        monkeypatch.setenv(whatsapp_web.NUMBER_FLAG, "919876543210")
        monkeypatch.setattr(whatsapp_web, "PROFILE_ROOT", tmp_path / "wa")
        with pytest.raises(whatsapp_web.WhatsAppWebError, match="empty"):
            whatsapp_web.send_text("   ")


class TestDigestText:
    def test_digest_names_new_jobs_and_the_dashboard(self, db, settings):
        text = whatsapp_web.digest_text(db, settings)
        assert "CareerPilot" in text
        assert "Naye jobs: 0" in text
        assert "http://127.0.0.1:8765" in text

    def test_digest_lists_a_strong_match(self, db, settings, make_job):
        from careerpilot.matching import analyze_job
        from careerpilot.models import CandidateEvidence
        from careerpilot.normalize import normalize_job
        from careerpilot.store import store_job

        outcome = store_job(db, normalize_job(make_job(
            title="VAPT Intern",
            description="Python, Linux, Burp Suite, Nmap, web application security.",
        )))
        analyze_job(db, outcome["job_id"], CandidateEvidence(
            source="manual", revision="test-wa", skills=[
                "Python", "Linux", "Burp Suite", "Nmap", "Web application security"],
            projects=[{"title": "ShadowAI", "technologies": ["Python"]}],
            total_experience_months=6, internship_months=6,
        ))
        text = whatsapp_web.digest_text(db, settings)
        assert "Acme Security" in text


class TestChunks:
    def test_short_message_is_one_part(self):
        assert whatsapp_web._chunks("hello") == ["hello"]

    def test_empty_text_has_no_parts(self):
        assert whatsapp_web._chunks("   ") == []

    def test_long_message_is_split_on_block_boundaries(self):
        blocks = [f"{i}. Acme Security — VAPT Intern\nhttps://acme.test/{i}"
                  for i in range(300)]
        text = "\n\n".join(blocks)
        parts = whatsapp_web._chunks(text)
        assert len(parts) > 1
        assert all(len(part) <= whatsapp_web.CHUNK_CHARS for part in parts)
        assert "\n\n".join(parts) == text
        # no job entry is cut: every block in a part is a whole original block
        whole = set(blocks)
        for part in parts:
            assert all(chunk in whole for chunk in part.split("\n\n"))

    def test_one_giant_line_is_hard_split(self):
        text = "x" * (whatsapp_web.CHUNK_CHARS * 2 + 10)
        parts = whatsapp_web._chunks(text)
        assert len(parts) == 3
        assert "".join(parts) == text
        assert all(len(part) <= whatsapp_web.CHUNK_CHARS for part in parts)

    def test_numbering_keeps_every_part_identifiable(self):
        parts = whatsapp_web._chunks("\n".join(["line"] * 3000))
        payloads = [f"({i}/{len(parts)})\n{part}" for i, part in enumerate(parts, 1)]
        assert payloads[0].startswith(f"(1/{len(parts)})")
        assert all(str(i) in payloads[i - 1][:8] for i in range(1, len(parts) + 1))

    def test_norm_ignores_whitespace(self):
        assert whatsapp_web._norm("a b\n\nc") == "abc"


class TestSchedulerHook:
    def test_skipped_when_switched_off(self, db, settings):
        from careerpilot.scheduler import _notify_whatsapp_web

        settings.settings.setdefault("notifications", {})["whatsapp_web"] = False
        data = _notify_whatsapp_web(db, settings)
        assert data["status"] == "skipped"
        assert "off" in data["reason"]

    def test_send_failure_is_reported_not_raised(self, db, settings, monkeypatch):
        from careerpilot.scheduler import _notify_whatsapp_web

        settings.settings.setdefault("notifications", {})["whatsapp_web"] = True
        monkeypatch.setenv(whatsapp_web.NUMBER_FLAG, "919876543210")

        def boom(text):
            raise whatsapp_web.WhatsAppWebError("session expired")

        monkeypatch.setattr(whatsapp_web, "send_text", boom)
        data = _notify_whatsapp_web(db, settings)
        assert data["status"] == "error"
        assert "session" in data["reason"]


class TestApplyLinks:
    def test_published_email_becomes_a_mailto_link(self):
        link = whatsapp_web._apply_link({"title": "VAPT Intern"}, "hr@acme.test")
        assert link.startswith("mailto:hr@acme.test?subject=")

    def test_official_url_is_used_without_an_email(self):
        link = whatsapp_web._apply_link(
            {"official_url": "https://boards.greenhouse.io/acme/jobs/1"}, None)
        assert link == "https://boards.greenhouse.io/acme/jobs/1"

    def test_source_url_is_the_last_resort(self):
        link = whatsapp_web._apply_link(
            {"source_url": "https://www.linkedin.com/jobs/view/123"}, None)
        assert link.endswith("/123")

    def test_manual_sources_have_no_link(self):
        assert whatsapp_web._apply_link({"source_url": "manual://linkedin/abc"}, None) is None


class TestFullJobList:
    def test_every_relevant_job_is_listed(self, db, settings, make_job):
        from careerpilot.normalize import normalize_job
        from careerpilot.store import store_job

        for index in range(3):
            store_job(db, normalize_job(make_job(
                title="VAPT Intern", company_name=f"Acme {index}",
                source_url=f"https://acme.test/jobs/{index}",
                official_url=f"https://acme.test/jobs/{index}",
                application_url=f"https://acme.test/jobs/{index}",
            )))
        text = whatsapp_web.digest_text(db, settings)
        for index in range(3):
            assert f"Acme {index}" in text
            assert f"https://acme.test/jobs/{index}" in text

    def test_unrelated_low_score_jobs_are_left_out(self, db, settings, make_job):
        from careerpilot.normalize import normalize_job
        from careerpilot.store import store_job

        store_job(db, normalize_job(make_job(
            title="Sales Executive", company_name="Shopmart",
            description="Retail sales targets and customer billing.",
            source_url="https://shopmart.test/jobs/1",
            official_url="https://shopmart.test/jobs/1",
            application_url="https://shopmart.test/jobs/1",
        )))
        text = whatsapp_web.digest_text(db, settings)
        assert "Shopmart" not in text


class TestSignature:
    def test_list_markers_are_ignored(self):
        sent = "8) Workstreet — Vulnerability Management Engineer\nhttps://x.test/1"
        seen = "8) Workstreet — Vulnerability Management Engineer\nhttps://x.test/1"
        assert whatsapp_web._signature(sent) in whatsapp_web._signature("preview " + seen)

    def test_numbered_and_bulleted_lines_still_match(self):
        assert whatsapp_web._signature("1. Acme\n- Pune") == whatsapp_web._signature("Acme\nPune")

    def test_link_preview_before_the_text_does_not_break_the_match(self):
        body = "(2/6)\n9) Appletlogic — Cyber Security Intern (74)"
        thread = "www.linkedin.com\nhttps://linkedin.test/1\nwww.linkedin.com\n" + body
        assert whatsapp_web._signature(body)[:80] in whatsapp_web._signature(thread)


class TestFocusSection:
    def _store(self, db, make_job, **overrides):
        from careerpilot.normalize import normalize_job
        from careerpilot.store import store_job

        payload = dict(
            title="VAPT Intern", company_name="Acme Security",
            description="Python, Linux, Burp Suite, Nmap, web application security.",
            source_url="https://acme.test/jobs/1",
            official_url="https://acme.test/jobs/1",
            application_url="https://acme.test/jobs/1",
        )
        payload.update(overrides)
        url = payload["source_url"]
        payload.setdefault("official_url", url)
        payload["official_url"] = overrides.get("official_url", url)
        payload["application_url"] = overrides.get("application_url", url)
        return store_job(db, normalize_job(make_job(**payload)))

    def test_focus_jobs_are_listed_before_the_rest(self, db, settings, make_job):
        self._store(db, make_job, title="VAPT Intern", company_name="Acme Focus",
                    source_url="https://acme.test/jobs/1")
        self._store(db, make_job, title="SOC Analyst L1", company_name="Beta Soc",
                    source_url="https://acme.test/jobs/2")
        text = whatsapp_web.digest_text(db, settings)
        assert text.index("FOCUS —") < text.index("Beta Soc")
        assert "Acme Focus" in text.split("FOCUS —")[1]

    def test_focus_job_is_listed_even_without_a_score(self, db, settings, make_job):
        self._store(db, make_job, title="Junior Penetration Tester",
                    company_name="Focus Labs", source_url="https://acme.test/f")
        text = whatsapp_web.digest_text(db, settings)
        assert "Focus Labs" in text

    def test_non_focus_unscored_job_stays_out(self, db, settings, make_job):
        self._store(db, make_job, title="Network Engineer", company_name="Plain Net",
                    description="Routing, switching, BGP and OSPF.",
                    source_url="https://acme.test/n")
        assert "Plain Net" not in whatsapp_web.digest_text(db, settings)


class TestEmojiTolerance:
    def test_emoji_is_ignored_like_whatsapp_renders_it(self):
        assert whatsapp_web._signature("focus save ho gaya ✅ bhai") == \
            whatsapp_web._signature("focus save ho gaya  bhai")

    def test_head_with_emoji_matches_the_thread_without_it(self):
        body = "CareerPilot: focus save ho gaya ✅\nJunior Penetration Tester + VAPT"
        thread = "CareerPilot: focus save ho gaya \nJunior Penetration Tester + VAPT"
        assert whatsapp_web._signature(body)[:80] in whatsapp_web._signature(thread)


class _FakeLocator:
    def __init__(self, page, kind):
        self.page = page
        self.kind = kind

    @property
    def first(self):
        return self

    def click(self):
        self.page.calls.append(("click", self.kind))

    def wait_for(self, timeout=0):
        self.page.calls.append(("wait_for", self.kind))

    def fill(self, value):
        self.page.calls.append(("fill", self.kind))
        self.page.filled.append(value)

    def count(self):
        return self.page.counts.get(self.kind, 1)


class _FakePage:
    """Just enough of the Playwright page for the chat-opening loop."""

    def __init__(self, *, counts=None):
        self.calls = []
        self.filled = []
        self.counts = counts or {}
        self.reloads = 0

    def locator(self, selector):
        return _FakeLocator(self, selector)

    def wait_for_selector(self, selector, timeout=0):
        self.calls.append(("wait_for_selector", selector))

    def wait_for_timeout(self, ms):
        pass

    def reload(self, wait_until=None):
        self.reloads += 1


class TestChatOpenRetry:
    def test_a_half_loaded_page_is_retried_once(self, monkeypatch):
        page = _FakePage()
        ready = {"count": 0}

        def composer_ready(page, timeout_ms):
            ready["count"] += 1
            return ready["count"] > 1

        monkeypatch.setattr(whatsapp_web, "_composer_ready", composer_ready)
        whatsapp_web._open_chat(page, "919876543210")
        assert ready["count"] == 2
        assert page.reloads == 1

    def test_the_number_is_typed_again_after_a_reload(self, monkeypatch):
        page = _FakePage()
        ready = {"count": 0}

        def composer_ready(page, timeout_ms):
            ready["count"] += 1
            return ready["count"] > 1

        monkeypatch.setattr(whatsapp_web, "_composer_ready", composer_ready)
        whatsapp_web._open_chat(page, "919876543210")
        assert page.filled == ["919876543210", "919876543210"]

    def test_a_chat_that_never_loads_raises_a_clear_error(self, monkeypatch):
        page = _FakePage()
        monkeypatch.setattr(whatsapp_web, "_composer_ready", lambda page, ms: False)
        with pytest.raises(whatsapp_web.WhatsAppWebError) as excinfo:
            whatsapp_web._open_chat(page, "919876543210", attempts=2)
        assert "message box" in str(excinfo.value)
        assert page.reloads == 1

    def test_no_result_for_the_number_is_reported(self, monkeypatch):
        page = _FakePage(counts={whatsapp_web.RESULT: 0})
        monkeypatch.setattr(whatsapp_web, "_composer_ready", lambda page, ms: True)
        with pytest.raises(whatsapp_web.WhatsAppWebError) as excinfo:
            whatsapp_web._open_chat(page, "919876543210")
        assert "no WhatsApp chat found" in str(excinfo.value)


class _HeaderPage:
    """Page stub for the header and delivery checks."""

    def __init__(self, header="", state="sent"):
        self.header = header
        self.state = state
        self.waits = 0

    def evaluate(self, script):
        if "header" in script:
            return self.header
        return self.state

    def wait_for_timeout(self, ms):
        self.waits += 1


class TestRecipientCheck:
    def test_message_yourself_chat_is_accepted(self):
        whatsapp_web._verify_recipient(_HeaderPage(header="Message yourself"), "919876543210")

    def test_the_configured_number_is_accepted(self):
        whatsapp_web._verify_recipient(_HeaderPage(header="+91 98765 43210"), "919876543210")

    def test_another_person_is_refused_before_anything_is_typed(self):
        page = _HeaderPage(header="Recruiter HR")
        with pytest.raises(whatsapp_web.WhatsAppWebError, match="not the configured number"):
            whatsapp_web._verify_recipient(page, "919876543210")


class TestDeliveryCheck:
    @pytest.mark.parametrize("state", ["sent", "delivered", "read"])
    def test_a_receipt_passes(self, state):
        assert whatsapp_web._verify_delivery(_HeaderPage(state=state)) == state

    def test_a_rejected_bubble_is_reported_as_not_delivered(self):
        with pytest.raises(whatsapp_web.WhatsAppWebError, match="rejected"):
            whatsapp_web._verify_delivery(_HeaderPage(state="failed"), timeout_ms=10)

    def test_a_pending_bubble_is_reported(self):
        with pytest.raises(whatsapp_web.WhatsAppWebError, match="pending"):
            whatsapp_web._verify_delivery(_HeaderPage(state="pending"), timeout_ms=10)

    def test_no_receipt_is_not_treated_as_sent(self):
        with pytest.raises(whatsapp_web.WhatsAppWebError, match="no delivery receipt"):
            whatsapp_web._verify_delivery(_HeaderPage(state="unknown"), timeout_ms=10)


class _Overrides:
    def __init__(self, base, values):
        self.base = base
        self.values = values

    def get(self, key, default=None):
        if key in self.values:
            return self.values[key]
        return self.base.get(key, default)

    def __getattr__(self, name):
        return getattr(self.base, name)


class TestDigestCap:
    def test_a_long_list_is_capped_and_says_how_many_remain(self, db, settings, make_job):
        from careerpilot.normalize import normalize_job
        from careerpilot.store import store_job

        for index in range(5):
            url = f"https://boards.greenhouse.io/acme/jobs/{index}"
            store_job(db, normalize_job(make_job(
                title=f"VAPT Intern {index}", source_url=url,
                official_url=url, application_url=url,
                location=f"Pune {index}",
                description=" ".join([f"duty{index}_{n}" for n in range(8)])
                + " python linux burp suite nmap",
            )))
        capped = _Overrides(settings, {"notifications.whatsapp_max_jobs": 2})
        text = whatsapp_web.digest_text(db, capped)
        assert "… aur 3" in text

    def test_the_whole_message_respects_the_character_cap(self, db, settings, make_job):
        from careerpilot.normalize import normalize_job
        from careerpilot.store import store_job

        for index in range(30):
            url = f"https://boards.greenhouse.io/acme/jobs/{index}"
            store_job(db, normalize_job(make_job(
                title=f"Security Analyst {index}", source_url=url,
                official_url=url, application_url=url,
                location=f"Chennai {index}",
                description=" ".join([f"duty{index}_{n}" for n in range(8)])
                + " python linux burp suite nmap",
            )))
        capped = _Overrides(settings, {"notifications.whatsapp_max_chars": 400})
        text = whatsapp_web.digest_text(db, capped)
        assert len(text) <= 400

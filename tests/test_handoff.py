"""Manual Resume Harness handoff: packet contents and reference attachment."""
from __future__ import annotations

from pathlib import Path

import pytest

from careerpilot.normalize import normalize_job
from careerpilot.store import store_job
from careerpilot.tracker import create_application, get_application
from integrations.resume_harness.handoff import (
    attach_reference,
    build_packet,
    create_handoff,
    packet_markdown,
)


@pytest.fixture()
def application(db, make_job):
    outcome = store_job(db, normalize_job(make_job()))
    return create_application(db, outcome["job_id"])["application"]


class TestPacket:
    def test_packet_contains_job_facts_only(self, db, application):
        packet = build_packet(db, application["id"])
        assert packet.company_name == "Acme Security"
        assert packet.job_title == "Security Analyst"
        assert packet.contact_details_included is False
        assert "untrusted" in packet.integrity_note.lower()
        text = packet_markdown(packet)
        assert packet.company_name in text
        assert "not an ATS score" in text

    def test_unknown_application_is_rejected(self, db):
        with pytest.raises(ValueError):
            build_packet(db, "app_missing")


class TestHandoff:
    def test_files_are_written_privately(self, db, application, tmp_path: Path):
        result = create_handoff(db, application["id"], tmp_path)
        packet_path = Path(result.packet_path)
        assert packet_path.exists()
        assert (packet_path.parent / "job_packet.json").exists()
        for path in packet_path.parent.iterdir():
            assert oct(path.stat().st_mode)[-3:] == "600"
        assert get_application(db, application["id"])["status"] == "RESUME_REQUESTED"

    def test_repeated_handoff_reuses_the_record(self, db, application, tmp_path: Path):
        first = create_handoff(db, application["id"], tmp_path)
        second = create_handoff(db, application["id"], tmp_path)
        assert first.handoff_id == second.handoff_id
        assert db.count("resume_handoff") == 1

    def test_unverified_reference_stays_unverified(self, db, application, tmp_path: Path):
        handoff = create_handoff(db, application["id"], tmp_path)
        result = attach_reference(db, handoff.handoff_id, str(tmp_path / "missing.pdf"))
        assert result["verified"] is False
        assert result["status"] == "reference_unverified"

    def test_existing_reference_marks_resume_ready(self, db, application, tmp_path: Path):
        handoff = create_handoff(db, application["id"], tmp_path)
        pdf = tmp_path / "resume.pdf"
        pdf.write_bytes(b"%PDF-1.4 test")
        result = attach_reference(db, handoff.handoff_id, str(pdf))
        assert result["verified"] is True
        assert result["status"] == "resume_ready"
        assert get_application(db, application["id"])["status"] == "RESUME_READY"

    def test_unknown_handoff_is_rejected(self, db):
        with pytest.raises(ValueError):
            attach_reference(db, "ho_missing", "/tmp/nope.pdf")

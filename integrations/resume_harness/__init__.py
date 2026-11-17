"""Controlled Resume Harness integration package (read-only boundary)."""
from .connector import ResumeHarnessConnector, load_manual_projection, project_profile
from .handoff import attach_reference, build_packet, create_handoff, packet_markdown
from .interface_discovery import InterfaceDiscoveryError, discover_interface, profile_projection
from .models import HandoffResult, InterfaceReport, JobPacket

__all__ = [
    "ResumeHarnessConnector", "load_manual_projection", "project_profile",
    "discover_interface", "profile_projection", "InterfaceDiscoveryError",
    "build_packet", "create_handoff", "attach_reference", "packet_markdown",
    "InterfaceReport", "JobPacket", "HandoffResult",
]

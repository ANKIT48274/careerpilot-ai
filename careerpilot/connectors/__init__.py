"""Connector registry."""
from __future__ import annotations

from .ashby import AshbyConnector
from .base import BaseConnector, ConnectorHealth, FetchError, PublicHTTPClient, title_matches
from .careers import CareersPageConnector
from .feeds import FeedConnector
from .greenhouse import GreenhouseConnector
from .lever import LeverConnector
from .linkedin_guest import LinkedInGuestConnector
from .workable import WorkableConnector
from .manual import ManualImportConnector, RestrictedPlatformError, detect_restricted_platform

CONNECTORS: dict[str, type[BaseConnector]] = {
    "greenhouse": GreenhouseConnector,
    "lever": LeverConnector,
    "ashby": AshbyConnector,
    "careers_page": CareersPageConnector,
    "feed": FeedConnector,
    "manual": ManualImportConnector,
    "linkedin_guest": LinkedInGuestConnector,
    "workable": WorkableConnector,
}

__all__ = [
    "BaseConnector", "ConnectorHealth", "FetchError", "PublicHTTPClient", "title_matches",
    "CONNECTORS", "get_connector", "GreenhouseConnector", "LeverConnector", "AshbyConnector",
    "CareersPageConnector", "FeedConnector", "ManualImportConnector",
    "LinkedInGuestConnector", "WorkableConnector",
    "RestrictedPlatformError", "detect_restricted_platform",
]


def get_connector(kind: str, client: PublicHTTPClient | None = None) -> BaseConnector:
    try:
        return CONNECTORS[kind](client=client)
    except KeyError as exc:
        raise ValueError(f"unknown connector kind: {kind}") from exc

from .amazon import AmazonConnector
from .apple import AppleConnector
from .ashby import AshbyConnector
from .base import Connector, Postings, RawJob, html_to_text
from .browser import BrowserConnector
from .cornerstone import CornerstoneConnector
from .google import GoogleConnector
from .greenhouse import GreenhouseConnector, LeverConnector
from .icims import ICIMSConnector
from .jsonld import JsonLdConnector
from .oracle import OracleConnector
from .smartrecruiters import SmartRecruitersConnector
from .taleo import TaleoConnector
from .workday import WorkdayConnector

REGISTRY: dict[str, Connector] = {
    c.name: c()
    for c in (
        WorkdayConnector,
        GreenhouseConnector,
        LeverConnector,
        AshbyConnector,
        SmartRecruitersConnector,
        OracleConnector,
        ICIMSConnector,
        CornerstoneConnector,
        BrowserConnector,
        JsonLdConnector,
        AmazonConnector,
        AppleConnector,
        GoogleConnector,
        TaleoConnector,
    )
}


def get(ats: str | None) -> Connector | None:
    return REGISTRY.get(ats or "")


__all__ = ["Connector", "Postings", "RawJob", "html_to_text", "REGISTRY", "get"]

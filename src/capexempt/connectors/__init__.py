from .base import Connector, RawJob, html_to_text
from .browser import BrowserConnector
from .greenhouse import GreenhouseConnector, LeverConnector
from .smartrecruiters import SmartRecruitersConnector
from .workday import WorkdayConnector

REGISTRY: dict[str, Connector] = {
    c.name: c()
    for c in (
        WorkdayConnector,
        GreenhouseConnector,
        LeverConnector,
        SmartRecruitersConnector,
        BrowserConnector,
    )
}


def get(ats: str | None) -> Connector | None:
    return REGISTRY.get(ats or "")


__all__ = ["Connector", "RawJob", "html_to_text", "REGISTRY", "get"]

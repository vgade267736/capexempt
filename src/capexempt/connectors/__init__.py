from .base import Connector, RawJob, html_to_text
from .greenhouse import GreenhouseConnector, LeverConnector
from .workday import WorkdayConnector

REGISTRY: dict[str, Connector] = {
    c.name: c() for c in (WorkdayConnector, GreenhouseConnector, LeverConnector)
}


def get(ats: str | None) -> Connector | None:
    return REGISTRY.get(ats or "")


__all__ = ["Connector", "RawJob", "html_to_text", "REGISTRY", "get"]

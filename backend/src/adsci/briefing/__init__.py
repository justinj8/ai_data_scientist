"""The automatic briefing written when data is loaded."""

from adsci.briefing.models import Finding, TableFrame
from adsci.briefing.planner import headline_for, plan_findings

__all__ = ["Finding", "TableFrame", "headline_for", "plan_findings"]

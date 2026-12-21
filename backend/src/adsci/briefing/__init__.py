"""The automatic briefing written when data is loaded."""

from typing import TYPE_CHECKING

from adsci.briefing.models import Briefing, BriefingStatus, Finding, TableFrame

if TYPE_CHECKING:
    from adsci.briefing.planner import headline_for, plan_findings

__all__ = ["Briefing", "BriefingStatus", "Finding", "TableFrame", "headline_for", "plan_findings"]


def __getattr__(name: str):
    # The planner pulls in plotly, sklearn and statsmodels: load it on first use, not when the server starts.
    if name in ("headline_for", "plan_findings"):
        from adsci.briefing import planner

        return getattr(planner, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

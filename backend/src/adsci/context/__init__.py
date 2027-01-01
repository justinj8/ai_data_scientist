"""Business context: what the data means, in the user's words.

A workspace's context holds a short description of the business, rules the agent must follow, metric definitions,
notes on columns and answers the user has marked as verified. The agent sees it in its system prompt and can search
it with the ``search_context`` tool; the reviewer checks answers against the metric definitions.
"""

from adsci.context.models import (
    ColumnNote,
    ContextEdit,
    MetricDef,
    VerifiedAnswer,
    VerifiedQuery,
    WorkspaceContext,
)

__all__ = ["ColumnNote", "ContextEdit", "MetricDef", "VerifiedAnswer", "VerifiedQuery", "WorkspaceContext"]

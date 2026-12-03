"""Name-based facts about columns that several features share: is a measure additive, does a name look like an id."""

from __future__ import annotations

import re

# Name tokens of a level or rate (not a flow): summing them over time is meaningless, so time detectors skip
# them. "daily"/"weekly" describe grain, not a level, so daily_sales stays additive.
NON_ADDITIVE = {
    "monthly",
    "yearly",
    "annual",
    "annualized",
    "avg",
    "average",
    "mean",
    "median",
    "rate",
    "ratio",
    "pct",
    "percent",
    "percentage",
    "per",
    "score",
    "tenure",
    "balance",
    "age",
    "price",
}
ID_NAME = re.compile(r"(^id$|_id$|[a-z]Id$|ID$)")


def name_tokens(name: str) -> list[str]:
    """Lower-case name tokens, split on _ - . / spaces and camelCase: "customerGroup_id" -> customer, group, id."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(name))
    return [w.lower() for w in re.split(r"[\s_\-./]+", spaced) if w]


def is_additive(measure: str) -> bool:
    return not (set(name_tokens(measure)) & NON_ADDITIVE)

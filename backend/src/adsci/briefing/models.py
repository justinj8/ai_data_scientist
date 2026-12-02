"""Data shapes for the automatic briefing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import pandas as pd
from pydantic import BaseModel

FindingKind = Literal["trend", "seasonality", "anomalies", "group_difference", "drivers", "ab_test", "data_quality"]


@dataclass
class TableFrame:
    """One table of a workspace. ``df`` may be a sample of a larger table of ``total_rows`` rows.

    ``total_rows`` 0 means unknown. ``truncated`` marks a frame known to be cut short (a row limit was hit) even
    when the true total is unknown or under-reported, so the planner treats it as a sample."""

    source: str
    table: str
    df: pd.DataFrame
    total_rows: int
    truncated: bool = False
    label: str | None = None  # how findings name the table when not by ``table`` (a combined dataset's name)


class Finding(BaseModel):
    """One briefing card. Every number in ``title``/``text`` appears in ``metrics``/``evidence`` in the
    unit it is written in, so the grounding check passes."""

    id: str  # f"{kind}:{table}:{subject}", stable across runs
    kind: FindingKind
    label: str
    value: str
    title: str
    text: str
    metrics: dict[str, bool | float | str | list] = {}  # bool first so flags stay booleans
    evidence: dict = {}
    chart: dict | None = None  # plain Plotly JSON
    importance: float
    source: str
    table: str
    method: str


class Briefing(BaseModel):
    """A workspace's stored briefing, built for the data whose ``fingerprint`` it carries."""

    fingerprint: str
    created_at: datetime
    headline: str
    subtitle: str
    findings: list[Finding]
    worded_by: Literal["template", "model"]
    model_id: str | None = None


class BriefingStatus(BaseModel):
    state: Literal["empty", "running", "ready", "error"]
    briefing: Briefing | None = None
    error: str | None = None

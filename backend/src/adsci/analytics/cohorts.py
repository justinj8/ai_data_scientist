"""Cohort retention: cohort x period-offset matrix of the share of each cohort active again, plus a mean curve.

A cohort is the period of an entity's first event; a cell is the % of the cohort with any event in offset k.
Offsets not yet observed (beyond the last period in the data) are None.
"""

from __future__ import annotations

from typing import Literal

import pandas as pd
from pydantic import BaseModel

_FREQS = ("W", "M", "Q")


class CohortResult(BaseModel):
    freq: str
    cohorts: list[str]
    sizes: list[int]
    periods: list[int]
    matrix: list[list[float | None]]
    mean_curve: list[float | None]
    truncated: bool


def _label(period: pd.Period, freq: str) -> str:
    if freq == "M":
        return f"{period.year}-{period.month:02d}"
    if freq == "Q":
        return f"{period.year}-Q{period.quarter}"
    iso = period.start_time.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def cohort_retention(
    df: pd.DataFrame,
    entity_col: str,
    date_col: str,
    freq: Literal["W", "M", "Q"] = "M",
    max_cohorts: int = 24,
    max_periods: int = 24,
) -> CohortResult:
    if freq not in _FREQS:
        raise ValueError(f"freq must be one of {_FREQS}, got {freq!r}")
    for col in (entity_col, date_col):
        if col not in df.columns:
            raise ValueError(f"column {col!r} not found")

    ev = pd.DataFrame({"e": df[entity_col], "d": pd.to_datetime(df[date_col], errors="coerce")}).dropna()
    if ev.empty:
        return CohortResult(freq=freq, cohorts=[], sizes=[], periods=[], matrix=[], mean_curve=[], truncated=False)

    ev["p"] = ev["d"].dt.to_period(freq).map(lambda p: p.ordinal)
    ev = ev.drop_duplicates(["e", "p"])
    ev["cohort"] = ev.groupby("e")["p"].transform("min")
    ev["k"] = ev["p"] - ev["cohort"]

    last = int(ev["p"].max())
    counts = ev.groupby(["cohort", "k"]).size().unstack(fill_value=0)
    all_cohorts = sorted(counts.index)
    kept = all_cohorts[-max_cohorts:]
    n_periods = min(max_periods, last - kept[0] + 1)
    truncated = len(kept) < len(all_cohorts) or (last - all_cohorts[0] + 1) > max_periods

    sizes = [int(counts.loc[c, 0]) for c in kept]
    matrix: list[list[float | None]] = []
    for c, size in zip(kept, sizes, strict=True):
        row: list[float | None] = []
        for k in range(n_periods):
            if c + k > last:
                row.append(None)
            else:
                n = int(counts.loc[c, k]) if k in counts.columns else 0
                row.append(round(100.0 * n / size, 2))
        matrix.append(row)

    mean_curve: list[float | None] = []
    for k in range(n_periods):
        obs = [(i, s) for i, (c, s) in enumerate(zip(kept, sizes, strict=True)) if c + k <= last]
        if not obs:
            mean_curve.append(None)
            continue
        num = sum(matrix[i][k] * s for i, s in obs)  # type: ignore[operator]
        mean_curve.append(round(float(num / sum(s for _, s in obs)), 2))

    labels = [_label(pd.Period(ordinal=c, freq=freq), freq) for c in kept]
    return CohortResult(
        freq=freq,
        cohorts=labels,
        sizes=sizes,
        periods=list(range(n_periods)),
        matrix=matrix,
        mean_curve=mean_curve,
        truncated=truncated,
    )

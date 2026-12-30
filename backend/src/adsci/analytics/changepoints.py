"""Change-point detection: when did a metric's level shift, and by how much?

The data is first bucketed into a regular series (daily totals, say), as forecasting does. Shifts in the mean
are found by binary segmentation: split where the drop in squared error is largest, keep the split only if it
pays for itself under a BIC-style penalty, and repeat on each side. The penalty uses a robust estimate of the
noise around a rolling median, inflated for autocorrelation (the long-run variance), so outliers and slow
drifts don't invent change points. A steady trend has no single change point; when a straight line explains the
series well, that is said instead. Each change gets the means before and after and the relative change; its
Welch p-value is descriptive only, since the split was chosen to maximise the difference. A strong weekly or
yearly cycle can show up as change points, and a warning says so.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from pydantic import BaseModel
from scipy import stats

from adsci.analytics.anomalies import prepare_series
from adsci.analytics.forecasting import _fmt

MAX_CHANGES = 8


class ChangePoint(BaseModel):
    date: str
    before_mean: float
    after_mean: float
    change: float
    rel_change: float | None
    p_value: float  # descriptive only: the split was chosen to maximise the difference


class Segment(BaseModel):
    start: str
    end: str
    mean: float
    periods: int


class ChangePointResult(BaseModel):
    freq: str
    agg: str
    n_periods: int
    changes: list[ChangePoint]
    segments: list[Segment]
    series: list[tuple[str, float]]
    warnings: list[str] = []
    interpretation: str = ""


def _best_split(y: np.ndarray, min_size: int) -> tuple[int, float]:
    n = len(y)
    if n < 2 * min_size:
        return -1, 0.0
    cs, cs2 = np.cumsum(y), np.cumsum(y**2)
    total_sse = cs2[-1] - cs[-1] ** 2 / n
    k = np.arange(min_size, n - min_size + 1)
    left = cs2[k - 1] - cs[k - 1] ** 2 / k
    right = (cs2[-1] - cs2[k - 1]) - (cs[-1] - cs[k - 1]) ** 2 / (n - k)
    gain = total_sse - (left + right)
    j = int(np.argmax(gain))
    return int(k[j]), float(gain[j])


def detect_changepoints(
    df: pd.DataFrame, date_col: str, value_col: str, min_segment: int | None = None, max_changes: int = MAX_CHANGES
) -> ChangePointResult:
    series, freq, agg = prepare_series(df, date_col, value_col)
    y = series.to_numpy(dtype=float)
    n = len(y)
    if n < 12:
        raise ValueError(f"Need at least 12 periods to find change points; the series has {n}.")
    min_size = min_segment or max(3, n // 20)
    # Noise around the local level (a rolling median keeps genuine level shifts out of it), then the long-run
    # variance sigma^2 (1 + rho) / (1 - rho), since autocorrelated noise wanders more than independent noise.
    w = max(3, min_size) | 1
    local = pd.Series(y).rolling(w, center=True, min_periods=1).median().to_numpy()
    resid = y - local
    sigma = float(np.median(np.abs(resid - np.median(resid))) * 1.4826) or float(np.std(y)) or 1.0
    rho = float(pd.Series(y - pd.Series(y).rolling(max(w, n // 4) | 1, center=True, min_periods=1).mean()
                          .to_numpy()).autocorr(1) or 0.0)
    rho = min(max(rho, 0.0), 0.95)
    lr_var = sigma**2 * (1 + rho) / (1 - rho)
    penalty = 2 * np.log(n) * lr_var * 1.5
    tt = np.arange(n)
    slope, icept = np.polyfit(tt, y, 1)
    ss = float(((y - y.mean()) ** 2).sum())
    trend_r2 = 1 - float(((y - (slope * tt + icept)) ** 2).sum()) / ss if ss else 0.0
    cps: list[int] = []
    queue = [(0, n)]
    while queue and len(cps) < max_changes:
        best = None
        for a, b in queue:
            k, gain = _best_split(y[a:b], min_size)
            if k > 0 and gain > penalty and (best is None or gain > best[2]):
                best = (a, b, gain, a + k)
        if best is None:
            break
        a, b, _, cut = best
        queue.remove((a, b))
        queue += [(a, cut), (cut, b)]
        cps.append(cut)
    cps.sort()
    bounds = [0, *cps, n]
    idx = series.index
    segs = [Segment(start=_fmt(idx[s], freq), end=_fmt(idx[e - 1], freq), mean=float(y[s:e].mean()), periods=e - s)
            for s, e in zip(bounds[:-1], bounds[1:], strict=True)]
    changes = []
    for i, c in enumerate(cps):
        a, b = y[bounds[i]:c], y[c:bounds[i + 2]]
        p = float(stats.ttest_ind(b, a, equal_var=False).pvalue) if len(a) > 1 and len(b) > 1 else 1.0
        changes.append(ChangePoint(
            date=_fmt(idx[c], freq), before_mean=float(a.mean()), after_mean=float(b.mean()),
            change=float(b.mean() - a.mean()), rel_change=float(b.mean() / a.mean() - 1) if a.mean() else None,
            p_value=p,
        ))
    warns = []
    lag = {"D": 7, "B": 5, "W": 52, "MS": 12, "M": 12, "ME": 12, "h": 24, "H": 24}.get(freq)
    if lag and n > 2 * lag:
        resid = y - pd.Series(y).rolling(lag, center=True, min_periods=1).mean().to_numpy()
        ac = pd.Series(resid).autocorr(lag)
        if ac is not None and ac > 0.5:
            warns.append(f"The series has a strong cycle every {lag} periods; some change points may be that cycle. "
                         "Aggregate to a coarser period to check.")
    years_by_month: dict[int, set[int]] = {}
    for c in cps:
        ts = pd.Timestamp(idx[c])
        years_by_month.setdefault(ts.month, set()).add(ts.year)
    if freq in ("D", "B", "W") and any(len(ys) >= 2 for ys in years_by_month.values()):
        warns.append("Some shifts recur at the same time of year, which points to seasonality (e.g. a holiday peak) "
                     "rather than a one-off change.")
    if trend_r2 > 0.6 and len(changes) >= 2:
        warns.append(f"A steady trend explains {trend_r2:.0%} of the variation ({slope:+.4g} per period). The change "
                     "points may just be steps along that trend rather than distinct events.")
    if not changes:
        interp = (f"No lasting shift in the level of {value_col} across {n} {freq} periods; "
                  "movements are within normal noise.")
    else:
        parts = [f"{len(changes)} lasting shift(s) in the level of {value_col} ({agg} per {freq} period):"]
        for ch in changes:
            rel = "" if ch.rel_change is None else f" ({ch.rel_change:+.1%})"
            parts.append(f"from {ch.date}, {ch.before_mean:.4g} -> {ch.after_mean:.4g}{rel};")
        parts.append("A change point marks when something changed, not why. (Its p-value is descriptive: the date "
                     "was chosen to maximise the difference.)")
        interp = " ".join(parts)
    return ChangePointResult(
        freq=freq, agg=agg, n_periods=n, changes=changes, segments=segs,
        series=[(_fmt(t, freq), float(v)) for t, v in series.items()], warnings=warns, interpretation=interp,
    )

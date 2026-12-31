"""Explain a change in a metric between two periods (or any two groups): which segments moved it, and how much.

Two kinds of metric:

- ``agg="sum"`` (revenue, orders, units): the change in the total is split across segments exactly, so the
  contributions add up to the total change. The total change is also split into a volume part (more or fewer rows)
  and an average part (a higher or lower value per row).
- ``agg="mean"`` (conversion rate, average order value): the change in the overall average is split into a mix
  effect (segments' shares of rows changed) and a rate effect (segments' own averages changed). The symmetric
  (midpoint) form is used, so mix + rate equals the total change with no leftover interaction term. A segment that
  exists in only one period counts as pure mix.

Dimensions are ranked by how unevenly the change falls across their segments, compared with a change spread in
proportion to each segment's baseline size (``unevenness``, 0 to 1): a dimension whose segments all moved by the
same proportion explains nothing, however many segments it has. Because a dimension with many small segments looks
uneven by chance alone, each score is compared with the same score after shuffling the period labels (a
permutation null), and dimensions are ranked by how far they stand above that noise. This is a decomposition of what changed,
not a causal explanation of why.
"""

from __future__ import annotations

from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel
from scipy import stats

from adsci.analytics.stats import _fmt_p

MAX_DIMENSIONS = 5
MAX_SEGMENTS = 50
TOP_SEGMENTS = 10
PERMUTATIONS = 19


class SegmentContribution(BaseModel):
    segment: str
    baseline: float  # segment total (sum) or segment mean (mean)
    comparison: float
    change: float
    contribution: float  # to the overall change, in metric units
    share_of_change: float | None  # contribution / overall change
    baseline_weight: float | None = None  # share of rows (mean metrics)
    comparison_weight: float | None = None
    mix_effect: float | None = None
    rate_effect: float | None = None


class DimensionBreakdown(BaseModel):
    dimension: str
    concentration: float  # largest |contribution| / sum of |contributions|: 1 means one segment explains it all
    unevenness: float  # 0: every segment moved in proportion to its baseline size; 1: the change sits elsewhere
    noise_unevenness: float | None = None  # mean unevenness when the period labels are shuffled (pure noise)
    signal: float | None = None  # (unevenness - noise) / noise sd: how far above chance the pattern is
    mix_effect: float | None = None
    rate_effect: float | None = None
    segments: list[SegmentContribution]
    other_segments: int = 0


class ChangeExplanation(BaseModel):
    metric: str
    agg: Literal["sum", "mean"]
    period_col: str
    baseline_label: str
    comparison_label: str
    baseline_value: float
    comparison_value: float
    change: float
    rel_change: float | None
    n_baseline: int
    n_comparison: int
    volume_effect: float | None = None  # sum metrics: change from the number of rows
    average_effect: float | None = None  # sum metrics: change from the value per row
    p_value: float | None = None  # mean metrics: Welch test of the overall change
    dimensions: list[DimensionBreakdown]
    summary: str
    warnings: list[str] = []


def _match(series: pd.Series, label: str) -> pd.Series:
    as_str = series.astype(str)
    mask = as_str == str(label)
    if not mask.any() and pd.api.types.is_datetime64_any_dtype(series):
        mask = as_str.str.startswith(str(label))
    if not mask.any() and pd.api.types.is_numeric_dtype(series):
        try:
            mask = series == float(label)
        except ValueError:
            pass
    return mask


def _breakdown_sum(b: pd.DataFrame, c: pd.DataFrame, dim: str, metric: str, total: float) -> DimensionBreakdown:
    sb = b.groupby(dim, dropna=False)[metric].sum()
    sc = c.groupby(dim, dropna=False)[metric].sum()
    idx = sb.index.union(sc.index)
    sb, sc = sb.reindex(idx, fill_value=0.0), sc.reindex(idx, fill_value=0.0)
    contrib = sc - sb
    base_total = float(sb.sum())
    expected = sb / base_total * total if base_total else pd.Series(total / len(idx), index=idx)
    segs = [
        SegmentContribution(
            segment=str(k), baseline=float(sb[k]), comparison=float(sc[k]), change=float(contrib[k]),
            contribution=float(contrib[k]), share_of_change=float(contrib[k] / total) if total else None,
        )
        for k in idx
    ]
    return _finish(dim, segs, expected, total)


def _breakdown_mean(b: pd.DataFrame, c: pd.DataFrame, dim: str, metric: str, total: float) -> DimensionBreakdown:
    gb, gc = b.groupby(dim, dropna=False)[metric], c.groupby(dim, dropna=False)[metric]
    mb, mc = gb.mean(), gc.mean()
    wb, wc = gb.size() / len(b), gc.size() / len(c)
    idx = mb.index.union(mc.index)
    mb, mc = mb.reindex(idx), mc.reindex(idx)
    wb, wc = wb.reindex(idx, fill_value=0.0), wc.reindex(idx, fill_value=0.0)
    # A segment present in one period only has no rate change: use its one observed mean on both sides.
    mb, mc = mb.fillna(mc), mc.fillna(mb)
    mix = (wc - wb) * (mb + mc) / 2
    rate = (mc - mb) * (wb + wc) / 2
    segs = []
    for k in idx:
        contrib = float(mix[k] + rate[k])
        segs.append(SegmentContribution(
            segment=str(k), baseline=float(mb[k]), comparison=float(mc[k]), change=float(mc[k] - mb[k]),
            contribution=contrib, share_of_change=contrib / total if total else None,
            baseline_weight=float(wb[k]), comparison_weight=float(wc[k]), mix_effect=float(mix[k]),
            rate_effect=float(rate[k]),
        ))
    out = _finish(dim, segs, wb * total, total)
    out.mix_effect, out.rate_effect = float(mix.sum()), float(rate.sum())
    return out


def _finish(dim: str, segs: list[SegmentContribution], expected: pd.Series, total: float) -> DimensionBreakdown:
    total_abs = sum(abs(s.contribution) for s in segs)
    dev = sum(abs(s.contribution - float(expected.get(s.segment, 0.0))) for s in segs)
    denom = 2 * max(total_abs, abs(total))
    segs.sort(key=lambda s: -abs(s.contribution))
    conc = abs(segs[0].contribution) / total_abs if total_abs else 0.0
    return DimensionBreakdown(
        dimension=dim, concentration=conc, unevenness=min(dev / denom, 1.0) if denom else 0.0,
        segments=segs[:TOP_SEGMENTS], other_segments=max(len(segs) - TOP_SEGMENTS, 0),
    )



def _permutation_null(b: pd.DataFrame, c: pd.DataFrame, dims: list[DimensionBreakdown], metric: str, fn,
                      seed: int = 0) -> None:
    both = pd.concat([b, c], ignore_index=True)
    reps = PERMUTATIONS if len(both) <= 500_000 else 9
    rng = np.random.default_rng(seed)
    nulls: dict[str, list[float]] = {d.dimension: [] for d in dims}
    for _ in range(reps):
        idx = rng.permutation(len(both))
        pb, pc = both.iloc[idx[: len(b)]], both.iloc[idx[len(b):]]
        tot = (pc[metric].sum() - pb[metric].sum()) if fn is _breakdown_sum else (pc[metric].mean() - pb[metric].mean())
        for d in dims:
            nulls[d.dimension].append(fn(pb, pc, d.dimension, metric, float(tot)).unevenness)
    for d in dims:
        v = np.asarray(nulls[d.dimension])
        d.noise_unevenness = float(v.mean())
        d.signal = float((d.unevenness - v.mean()) / max(v.std(ddof=1), 0.02))


def _f(v: float) -> str:
    return f"{v:,.0f}" if abs(v) >= 10_000 else f"{v:.4g}"


def explain_change(
    df: pd.DataFrame,
    metric: str,
    period_col: str,
    baseline: str,
    comparison: str,
    dimensions: list[str],
    agg: Literal["sum", "mean"] = "sum",
) -> ChangeExplanation:
    """Decompose the change in ``metric`` from rows where ``period_col == baseline`` to rows where it equals
    ``comparison``, across each of ``dimensions``."""
    for c in [metric, period_col, *dimensions]:
        if c not in df.columns:
            raise ValueError(f"Column '{c}' not found.")
    if not dimensions:
        raise ValueError("Give at least one dimension to break the change down by (e.g. region, channel).")
    if len(dimensions) > MAX_DIMENSIONS:
        raise ValueError(f"At most {MAX_DIMENSIONS} dimensions at a time.")
    if period_col in dimensions or metric in dimensions:
        raise ValueError("The dimensions must differ from the metric and the period column.")
    data = df[[metric, period_col, *dimensions]].copy()
    y = pd.to_numeric(data[metric], errors="coerce") if not pd.api.types.is_bool_dtype(data[metric]) \
        else data[metric].astype(float)
    if y.notna().sum() == 0:
        raise ValueError(f"'{metric}' must be numeric (or 0/1 for a rate).")
    data[metric] = y
    data = data.dropna(subset=[metric])
    for d in dimensions:
        data[d] = data[d].astype("string").fillna("(missing)")
    b, c = data[_match(data[period_col], baseline)], data[_match(data[period_col], comparison)]
    if b.empty or c.empty:
        levels = data[period_col].astype(str).value_counts().index[:12].tolist()
        empty = baseline if b.empty else comparison
        raise ValueError(f"No rows where {period_col} = {empty!r}. Some values of {period_col}: {levels}. "
                         "To compare date ranges, first label them in SQL (CASE WHEN ... THEN 'before' ELSE 'after').")
    warns: list[str] = []
    for d in dimensions:
        levels = data[d].nunique()
        if levels > MAX_SEGMENTS:
            raise ValueError(f"'{d}' has {levels} segments (the limit is {MAX_SEGMENTS}); pick a coarser column "
                             "or group small segments into 'Other' in SQL.")

    if agg == "sum":
        vb, vc = float(b[metric].sum()), float(c[metric].sum())
    else:
        vb, vc = float(b[metric].mean()), float(c[metric].mean())
    total = vc - vb
    if abs(total) < 1e-12 * max(abs(vb), 1.0):
        total = 0.0
    rel = total / vb if vb else None

    volume = average = p = None
    if agg == "sum":
        nb, nc, mb, mc = len(b), len(c), float(b[metric].mean()), float(c[metric].mean())
        volume, average = (nc - nb) * (mb + mc) / 2, (mc - mb) * (nb + nc) / 2
    elif len(b) > 1 and len(c) > 1:
        p = float(stats.ttest_ind(c[metric], b[metric], equal_var=False).pvalue)

    fn = _breakdown_sum if agg == "sum" else _breakdown_mean
    dims = [fn(b, c, d, metric, total) for d in dimensions]
    _permutation_null(b, c, dims, metric, fn)
    dims.sort(key=lambda x: -(x.signal if x.signal is not None else x.unevenness))
    if all((d.signal or 0) < 2 for d in dims):
        warns.append("No dimension stands out from chance: the change is spread across segments about as evenly as "
                     "random noise would leave it.")

    if abs(total) < 1e-12 * max(abs(vb), 1.0):
        warns.append("The metric did not change, so there is nothing to attribute; segment movements cancel out.")
    if agg == "mean" and p is not None and p >= 0.05:
        warns.append(f"The overall change is not statistically significant (Welch {_fmt_p(p)}); the breakdown may "
                     "describe noise.")
    small = min(len(b), len(c))
    if small < 30:
        warns.append(f"Only {small} rows in the smaller period; segment-level numbers are noisy.")

    word = "total" if agg == "sum" else "average"
    rel_txt = f" ({rel:+.1%})" if rel is not None else ""
    lead = dims[0]
    top = lead.segments[0]
    share = f", {top.share_of_change:.0%} of the change" if top.share_of_change is not None and total else ""
    parts = [f"The {word} {metric} went from {_f(vb)} ({baseline}) to {_f(vc)} ({comparison}), a change of "
             f"{_f(total)}{rel_txt}."]
    if total:
        parts.append(f"By {lead.dimension}, the largest contributor is {lead.dimension}={top.segment} "
                     f"({_f(top.contribution)}{share}).")
        if agg == "mean" and lead.mix_effect is not None:
            parts.append(f"Across {lead.dimension}, {_f(lead.rate_effect)} comes from segments' own averages changing "
                         f"(rate) and {_f(lead.mix_effect)} from shifts in segment shares (mix).")
        if agg == "sum" and volume is not None:
            parts.append(f"Of the total change, {_f(volume)} comes from the number of rows and {_f(average)} from "
                         "the value per row.")
    parts.append("This describes where the change happened, not what caused it.")
    return ChangeExplanation(
        metric=metric, agg=agg, period_col=period_col, baseline_label=str(baseline), comparison_label=str(comparison),
        baseline_value=vb, comparison_value=vc, change=total, rel_change=rel, n_baseline=len(b), n_comparison=len(c),
        volume_effect=volume, average_effect=average, p_value=p, dimensions=dims, summary=" ".join(parts),
        warnings=warns,
    )

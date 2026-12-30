"""Bootstrap confidence intervals for statistics that have no simple formula, and experiment planning.

Bootstrap: the median, a percentile, a trimmed mean, the standard deviation, or a ratio of sums (revenue per
visitor, average order value from totals) for one group, or the difference between two groups. BCa intervals
(bias-corrected and accelerated) are used up to 5,000 rows per group; larger samples, ratios, and the rare
degenerate BCa case use percentile intervals. Rows are resampled whole, so a ratio keeps its numerator and denominator paired.

Experiment planning: the sample size per variant needed to detect a given lift at a given power, for a 0/1 or a
continuous metric, with a Bonferroni split of alpha across several treatments, and the run time at a given
daily traffic.
"""

from __future__ import annotations

import warnings
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel
from scipy import stats

Statistic = Literal["mean", "median", "percentile", "trimmed_mean", "std", "ratio"]
MAX_BOOT_ROWS = 200_000
BCA_MAX_N = 5_000


class BootstrapResult(BaseModel):
    statistic: str
    column: str
    denominator: str | None = None
    groups: dict[str, float]  # estimate per group (or "all")
    group_n: dict[str, int]
    estimate: float  # the single group's value, or b - a for two groups
    ci_low: float
    ci_high: float
    method: str
    compared: tuple[str, str] | None = None
    n_resamples: int
    warnings: list[str] = []
    interpretation: str = ""


def _stat_fn(statistic: Statistic, q: float):
    if statistic == "mean":
        return lambda x, axis=-1: np.mean(x, axis=axis)
    if statistic == "median":
        return lambda x, axis=-1: np.median(x, axis=axis)
    if statistic == "percentile":
        return lambda x, axis=-1: np.percentile(x, q, axis=axis)
    if statistic == "trimmed_mean":
        return lambda x, axis=-1: stats.trim_mean(x, 0.1, axis=axis)
    if statistic == "std":
        return lambda x, axis=-1: np.std(x, ddof=1, axis=axis)
    raise ValueError(statistic)


def bootstrap_ci(
    df: pd.DataFrame,
    column: str,
    statistic: Statistic = "median",
    group_col: str | None = None,
    groups: list[str] | None = None,
    denominator: str | None = None,
    percentile: float = 90.0,
    level: float = 0.95,
    n_resamples: int = 2000,
    seed: int = 0,
) -> BootstrapResult:
    if statistic == "ratio" and not denominator:
        raise ValueError("A ratio needs a denominator column (e.g. revenue / visitors).")
    cols = [column] + ([denominator] if statistic == "ratio" else []) + ([group_col] if group_col else [])
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"Column(s) not found: {', '.join(missing)}.")
    data = df[cols].copy()
    for c in [column] + ([denominator] if statistic == "ratio" else []):
        data[c] = pd.to_numeric(data[c], errors="coerce")
    data = data.dropna()
    num_cols = [column] + ([denominator] if statistic == "ratio" else [])
    finite = np.isfinite(data[num_cols].to_numpy(float)).all(axis=1)
    warns: list[str] = []
    if not finite.all():
        warns.append(f"{int((~finite).sum()):,} rows with infinite values were left out.")
        data = data[finite]
    rng = np.random.default_rng(seed)
    full = data
    if len(data) > MAX_BOOT_ROWS:
        data = data.sample(MAX_BOOT_ROWS, random_state=seed)
        warns.append(f"The interval is bootstrapped from a random sample of {MAX_BOOT_ROWS:,} rows; the estimate uses "
                     f"all {len(full):,}.")

    if group_col:
        g = data[group_col].astype(str)
        if groups is None and g.nunique() != 2:
            raise ValueError(f"'{group_col}' has {g.nunique()} levels; pass groups=[baseline, comparison] to choose "
                             "the two to compare.")
        levels = groups or sorted(g.unique().tolist())
        if len(levels) != 2:
            raise ValueError(f"Comparing groups needs exactly two levels of '{group_col}'.")
        levels = [str(x) for x in levels]
        unknown = [lv for lv in levels if lv not in set(g)]
        if unknown:
            raise ValueError(f"No rows where {group_col} = {unknown[0]!r}.")
        parts = [data[g == lv] for lv in levels]
        gf = full[group_col].astype(str)
        full_parts = [full[gf == lv] for lv in levels]
        if any(len(p) < 5 for p in parts):
            raise ValueError("Each group needs at least 5 rows.")
    else:
        levels, parts, full_parts = ["all"], [data], [full]
        if len(data) < 5:
            raise ValueError("Need at least 5 rows.")

    if statistic == "ratio":
        def est(p: pd.DataFrame) -> float:
            d = p[denominator].sum()
            if d == 0:
                raise ValueError(f"The total of '{denominator}' is 0, so the ratio is undefined.")
            return float(p[column].sum() / d)

        values = {lv: est(p) for lv, p in zip(levels, full_parts, strict=True)}
        samples = []
        for p in parts:
            num, den = p[column].to_numpy(float), p[denominator].to_numpy(float)
            out = np.empty(n_resamples)
            step = max(1, 2_000_000 // len(p))  # keep each batch of indices to ~16 MB
            for b0 in range(0, n_resamples, step):
                idx = rng.integers(0, len(p), (min(step, n_resamples - b0), len(p)))
                with np.errstate(divide="ignore", invalid="ignore"):
                    out[b0:b0 + len(idx)] = num[idx].sum(1) / den[idx].sum(1)
            samples.append(out)
        boot = samples[0] if len(parts) == 1 else samples[1] - samples[0]
        point = values[levels[0]] if len(parts) == 1 else values[levels[1]] - values[levels[0]]
        a = (1 - level) / 2
        lo, hi = np.nanpercentile(boot, [100 * a, 100 * (1 - a)])
        method = "percentile (paired rows)"
    else:
        fn = _stat_fn(statistic, percentile)
        arrays = [p[column].to_numpy(float) for p in parts]
        values = {lv: float(fn(p[column].to_numpy(float))) for lv, p in zip(levels, full_parts, strict=True)}
        if len(arrays) == 1:
            def stat(x, axis=-1):
                return fn(x, axis=axis)
            point = values["all"]
        else:
            def stat(x, y, axis=-1):
                return fn(y, axis=axis) - fn(x, axis=axis)
            point = values[levels[1]] - values[levels[0]]
        # BCa's jackknife costs O(n^2); past a few thousand rows the percentile interval is already accurate.
        method = "BCa" if max(len(x) for x in arrays) <= BCA_MAX_N else "percentile"
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            res = stats.bootstrap(tuple(arrays), stat, n_resamples=n_resamples, confidence_level=level,
                                  method=method, random_state=rng, vectorized=True, batch=200)
            lo, hi = res.confidence_interval
            if not (np.isfinite(lo) and np.isfinite(hi)):
                res = stats.bootstrap(tuple(arrays), stat, n_resamples=n_resamples, confidence_level=level,
                                      method="percentile", random_state=rng, vectorized=True, batch=200)
                lo, hi = res.confidence_interval
                method = "percentile"
        if statistic in ("median", "percentile") and min(len(np.unique(x)) for x in arrays) < 20:
            warns.append("Few distinct values: bootstrap intervals for a median or percentile are coarse and can be "
                         "too narrow.")
    name = {"percentile": f"p{percentile:g}", "ratio": f"sum({column}) / sum({denominator})",
            "trimmed_mean": "10% trimmed mean"}.get(statistic, statistic)
    if not (np.isfinite(point) and np.isfinite(lo) and np.isfinite(hi)):
        raise ValueError("The statistic is undefined on this data (e.g. a zero denominator in some resamples).")
    if len(levels) == 2:
        excl = not (lo <= 0 <= hi)
        subject = name if statistic == "ratio" else f"{name} of {column}"
        interp = (f"The {subject} is {values[levels[1]]:.4g} for "
                  f"{group_col}={levels[1]} vs {values[levels[0]]:.4g} for {levels[0]}: a difference of {point:.4g} "
                  f"({level:.0%} CI {lo:.4g} to {hi:.4g}, {method}). The interval "
                  f"{'excludes' if excl else 'includes'} zero, so the difference is "
                  f"{'statistically clear' if excl else 'not statistically clear'}.")
    else:
        subject = name if statistic == "ratio" else f"{name} of {column}"
        interp = (f"The {subject} is {point:.4g} ({level:.0%} CI {lo:.4g} to {hi:.4g}, {method} bootstrap, "
                  f"n = {len(data):,}).")
    return BootstrapResult(
        statistic=name, column=column, denominator=denominator if statistic == "ratio" else None, groups=values,
        group_n={lv: len(p) for lv, p in zip(levels, parts, strict=True)}, estimate=float(point), ci_low=float(lo),
        ci_high=float(hi), method=method, compared=(levels[0], levels[1]) if len(levels) == 2 else None,
        n_resamples=n_resamples, warnings=warns, interpretation=interp,
    )


class PlanResult(BaseModel):
    metric_kind: Literal["binary", "continuous"]
    baseline: float
    std: float | None
    mde_abs: float
    mde_rel: float | None
    alpha: float
    alpha_per_comparison: float
    power: float
    variants: int
    n_per_variant: int
    n_total: int
    days: float | None = None
    sensitivity: list[tuple[float, int]]  # (relative lift, n per variant)
    warnings: list[str] = []
    interpretation: str = ""


def _n_needed(kind: str, base: float, sd: float | None, delta: float, alpha: float, power: float) -> int:
    za, zb = stats.norm.ppf(1 - alpha / 2), stats.norm.ppf(power)
    if kind == "binary":
        p1, p2 = base, base + delta
        if not 0 < p2 < 1:
            raise ValueError("The target rate falls outside 0-1; use a smaller lift.")
        pbar = (p1 + p2) / 2
        n = (za * np.sqrt(2 * pbar * (1 - pbar)) + zb * np.sqrt(p1 * (1 - p1) + p2 * (1 - p2))) ** 2 / delta**2
    else:
        n = 2 * ((za + zb) * sd / delta) ** 2
    return int(np.ceil(n))


def plan_experiment(
    baseline: float | None = None,
    mde_rel: float | None = None,
    mde_abs: float | None = None,
    std: float | None = None,
    metric_kind: Literal["binary", "continuous"] | None = None,
    alpha: float = 0.05,
    power: float = 0.8,
    variants: int = 2,
    daily_traffic: float | None = None,
    df: pd.DataFrame | None = None,
    metric_col: str | None = None,
) -> PlanResult:
    """Sample size for an A/B test. The baseline (and the standard deviation for a continuous metric) can be
    given, or estimated from ``metric_col`` in ``df`` (historical data)."""
    warns: list[str] = []
    if df is not None and metric_col:
        if metric_col not in df.columns:
            raise ValueError(f"Column '{metric_col}' not found.")
        y = pd.to_numeric(df[metric_col], errors="coerce").dropna()
        if y.empty:
            raise ValueError(f"'{metric_col}' has no numeric values.")
        kind_guess = "binary" if set(y.unique()) <= {0, 1} else "continuous"
        metric_kind = metric_kind or kind_guess
        baseline = float(y.mean()) if baseline is None else baseline
        std = float(y.std(ddof=1)) if std is None and metric_kind == "continuous" else std
        warns.append(f"Baseline estimated from {len(y):,} historical rows of {metric_col}.")
    if baseline is None:
        raise ValueError("Give the baseline (current rate or mean), or the data and metric_col to estimate it.")
    metric_kind = metric_kind or ("binary" if 0 < baseline < 1 and std is None else "continuous")
    if metric_kind == "continuous" and not std:
        raise ValueError("A continuous metric needs its standard deviation (std), or data to estimate it.")
    if metric_kind == "binary" and not 0 < baseline < 1:
        raise ValueError("A 0/1 metric's baseline must be a rate between 0 and 1.")
    if mde_abs is None:
        if mde_rel is None:
            raise ValueError("Give the smallest lift worth detecting: mde_rel (e.g. 0.05 for +5%) or mde_abs.")
        mde_abs = baseline * mde_rel
    if mde_abs == 0:
        raise ValueError("The lift to detect must be non-zero.")
    if not 0 < alpha < 0.5 or not 0.5 < power < 1:
        raise ValueError("alpha must be between 0 and 0.5, and power between 0.5 and 1.")
    if not 2 <= variants <= 10:
        raise ValueError("variants counts the control too: 2 to 10.")
    a_each = alpha / (variants - 1)
    n = _n_needed(metric_kind, baseline, std, mde_abs, a_each, power)
    rel = mde_abs / baseline if baseline else None
    sens = []
    for r in ((0.01, 0.02, 0.05, 0.1, 0.2) if baseline else ()):
        try:
            sens.append((r, _n_needed(metric_kind, baseline, std, baseline * r, a_each, power)))
        except (ValueError, OverflowError):
            continue
    days = n * variants / daily_traffic if daily_traffic else None
    if days is not None and days < 7:
        warns.append("Run for at least a full week even if the sample fills sooner, so every weekday is covered.")
    if variants > 2:
        warns.append(f"Alpha is split across {variants - 1} comparisons with the control (Bonferroni), "
                     f"{a_each:.3g} each.")
    lift = f"{mde_abs:+.4g}" + (f" ({rel:+.1%})" if rel is not None else "")
    interp = (f"To detect a lift of {lift} from a baseline of {baseline:.4g} with {power:.0%} power at alpha {alpha:g}, "
              f"you need {n:,} per variant ({n * variants:,} in total)"
              + (f", about {days:.1f} days at {daily_traffic:,.0f} per day" if days is not None else "") + ".")
    return PlanResult(
        metric_kind=metric_kind, baseline=baseline, std=std, mde_abs=mde_abs, mde_rel=rel, alpha=alpha,
        alpha_per_comparison=a_each, power=power, variants=variants, n_per_variant=n, n_total=n * variants,
        days=days, sensitivity=sens, warnings=warns, interpretation=interp,
    )

"""A/B test readout: lift with CI, Holm-adjusted p-values, sample-ratio check and minimum detectable effect.

- Binary metrics (values in {0, 1}): two-proportion z-test (pooled SE for the p-value, unpooled Wald CI for the lift).
- Continuous metrics: Welch t-test and Welch CI.
- Relative lift gets its own CI by the delta method on the ratio of means (not the absolute CI divided by the
  control mean, which ignores the control's own noise).
- CUPED: with a pre-experiment covariate (the same metric before assignment, say), the metric is adjusted by
  theta * (x - mean x), with theta pooled across arms. Lift stays unbiased under randomization and the variance
  shrinks by about the squared correlation.
- The sample-ratio check compares arm sizes with the planned split (equal unless given).
- Several treatments are compared with the control and Holm-adjusted.
- No "observed power": it is a function of the p-value and adds nothing. The minimum detectable effect at 80% power
  says what the test could have found.
"""

from __future__ import annotations

import re
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel
from scipy import stats
from statsmodels.stats.proportion import proportion_confint

from adsci.analytics.stats import _fmt_p, _welch_ci, holm_adjust

MIN_VARIANTS, MAX_VARIANTS = 2, 4
SRM_ALPHA = 0.001
TARGET_POWER = 0.8
_CONTROL_NAMES = re.compile(r"^(a|control|ctrl|baseline)$", re.IGNORECASE)


class VariantResult(BaseModel):
    variant: str
    n: int
    mean: float
    ci_low: float
    ci_high: float
    abs_lift: float
    abs_lift_ci: tuple[float, float]
    rel_lift: float | None
    rel_lift_ci: tuple[float, float] | None = None
    p_value: float
    p_adjusted: float
    significant: bool


class ABTestResult(BaseModel):
    metric_kind: Literal["binary", "continuous"]
    control: str
    control_n: int
    control_mean: float
    control_ci: tuple[float, float] | None = None
    variants: list[VariantResult]
    srm_p_value: float
    srm_detected: bool
    expected_split: dict[str, float] = {}
    mde_abs: float
    mde_rel: float | None = None
    alpha: float
    cuped: bool = False
    cuped_covariate: str | None = None
    variance_reduction: float | None = None
    notes: list[str] = []


def _is_binary(s: pd.Series) -> bool:
    return set(s.unique()) <= {0, 1}


def _pick_control(levels: list[str], counts: pd.Series, control: str | None) -> str:
    if control is not None:
        if str(control) not in levels:
            raise ValueError(f"control '{control}' is not a level of the variant column; levels are {levels}.")
        return str(control)
    named = [lv for lv in levels if _CONTROL_NAMES.match(lv)]
    return named[0] if named else str(counts.idxmax())


def _rel_ci(t: np.ndarray, c: np.ndarray, z_crit: float) -> tuple[float, float] | None:
    """Delta-method CI for mean(t) / mean(c) - 1 with independent arms."""
    mt, mc = float(t.mean()), float(c.mean())
    if mc == 0:
        return None
    ratio = mt / mc
    var = (t.var(ddof=1) / len(t)) / mc**2 + mt**2 * (c.var(ddof=1) / len(c)) / mc**4
    half = z_crit * float(np.sqrt(var))
    return (ratio - 1 - half, ratio - 1 + half)


def _normalize_split(levels: list[str], expected_split: dict[str, float] | None) -> dict[str, float]:
    if not expected_split:
        return {lv: 1 / len(levels) for lv in levels}
    split = {str(k): float(v) for k, v in expected_split.items()}
    missing = [lv for lv in levels if lv not in split]
    extra = [k for k in split if k not in levels]
    if missing or extra:
        raise ValueError(f"expected_split must give a share for every variant {levels}; "
                         f"missing {missing or 'none'}, unknown {extra or 'none'}.")
    if any(v <= 0 for v in split.values()):
        raise ValueError("expected_split shares must be positive.")
    total = sum(split.values())
    return {lv: split[lv] / total for lv in levels}


def ab_test(
    df: pd.DataFrame,
    variant_col: str,
    metric_col: str,
    control: str | None = None,
    alpha: float = 0.05,
    covariate_col: str | None = None,
    expected_split: dict[str, float] | None = None,
) -> ABTestResult:
    """Read out an experiment: each treatment variant against the control on ``metric_col``.

    ``covariate_col``: a pre-experiment covariate for CUPED variance reduction (it must not be affected by the
    treatment). ``expected_split``: the planned share of traffic per variant, for the sample-ratio check."""
    cols = [variant_col, metric_col] + ([covariate_col] if covariate_col else [])
    assigned = df[variant_col].dropna().astype(str)  # every assigned row counts for the sample-ratio check
    data = df[cols].dropna().copy()
    dropped_rows = int(len(assigned) - len(data))
    data[variant_col] = data[variant_col].astype(str)
    levels = sorted(data[variant_col].unique())
    if not MIN_VARIANTS <= len(levels) <= MAX_VARIANTS:
        raise ValueError(f"'{variant_col}' needs 2 to 4 variants; found {len(levels)}.")
    counts = data[variant_col].value_counts()
    ctrl = _pick_control(levels, counts, control)

    binary = kind_binary = _is_binary(data[metric_col])
    y = data[metric_col].astype(float)
    notes: list[str] = []
    if dropped_rows:
        what = f"{metric_col} or {covariate_col}" if covariate_col else metric_col
        notes.append(f"{dropped_rows:,} assigned rows have no {what} and are left out of the lift.")
    variance_reduction = None
    if covariate_col:
        x = pd.to_numeric(data[covariate_col], errors="coerce").astype(float)
        if x.isna().any() or x.nunique() < 2:
            raise ValueError(f"CUPED covariate '{covariate_col}' must be numeric and vary across rows.")
        # theta from within-arm covariances, so a real treatment effect on y can't leak into it.
        arm = data[variant_col]
        xc = x - x.groupby(arm).transform("mean")
        yc = y - y.groupby(arm).transform("mean")
        var_x = float((xc**2).sum())
        theta = float((xc * yc).sum()) / var_x if var_x > 0 else 0.0
        before = float((yc**2).sum())
        y = y - theta * (x - x.mean())
        after = float(((y - y.groupby(arm).transform("mean")) ** 2).sum())
        variance_reduction = 1 - after / before if before > 0 else 0.0
        binary = False  # adjusted values are no longer 0/1; the Welch test on them is the CUPED test
        notes.append(
            f"CUPED on {covariate_col} (theta = {theta:.4g}) cut the metric's variance by {variance_reduction:.0%}. "
            "Means shown are covariate-adjusted; the covariate must be measured before assignment."
        )
    groups = {lv: y[data[variant_col] == lv].to_numpy() for lv in levels}
    if min(len(v) for v in groups.values()) < 2:
        raise ValueError("Each variant needs at least 2 rows with a non-null metric.")
    c = groups[ctrl]
    z_crit = stats.norm.ppf(1 - alpha / 2)

    rows, raw_p, ses = [], [], []
    for lv in levels:
        if lv == ctrl:
            continue
        t = groups[lv]
        diff = float(t.mean() - c.mean())
        if binary:
            pt, pc = t.mean(), c.mean()
            pooled = (t.sum() + c.sum()) / (len(t) + len(c))
            se_pool = float(np.sqrt(pooled * (1 - pooled) * (1 / len(t) + 1 / len(c))))
            se_unpool = float(np.sqrt(pt * (1 - pt) / len(t) + pc * (1 - pc) / len(c)))
            z = diff / se_pool if se_pool > 0 else 0.0
            p = float(2 * stats.norm.sf(abs(z)))
            ci = (diff - z_crit * se_unpool, diff + z_crit * se_unpool)
            lo, hi = proportion_confint(int(t.sum()), len(t), alpha=alpha, method="wilson")
        else:
            res = stats.ttest_ind(t, c, equal_var=False)
            p = float(res.pvalue)
            ci = _welch_ci(t, c, level=1 - alpha)
            se_pool = float(np.sqrt(t.var(ddof=1) / len(t) + c.var(ddof=1) / len(c)))
            tcrit = stats.t.ppf(1 - alpha / 2, len(t) - 1)
            half = tcrit * t.std(ddof=1) / np.sqrt(len(t))
            lo, hi = t.mean() - half, t.mean() + half
        raw_p.append(p)
        ses.append(se_pool)
        rel = diff / float(c.mean()) if c.mean() != 0 else None
        rows.append(VariantResult(
            variant=lv, n=len(t), mean=float(t.mean()), ci_low=float(lo), ci_high=float(hi), abs_lift=diff,
            abs_lift_ci=(float(ci[0]), float(ci[1])), rel_lift=rel, rel_lift_ci=_rel_ci(t, c, z_crit),
            p_value=p, p_adjusted=p, significant=p < alpha,
        ))

    if len(rows) > 1:
        adj = holm_adjust(raw_p)
        for r, pa in zip(rows, adj, strict=True):
            r.p_adjusted = float(pa)
            r.significant = bool(pa < alpha)
        notes.append("p-values are Holm-adjusted for comparing several variants with the control.")

    split = _normalize_split(levels, expected_split)
    observed = np.array([int((assigned == lv).sum()) for lv in levels])
    expected = np.array([split[lv] for lv in levels]) * observed.sum()
    srm_p = float(stats.chisquare(observed, expected).pvalue)
    srm = srm_p < SRM_ALPHA
    if srm:
        plan = "an equal split" if not expected_split else f"the planned split {split}"
        notes.append(
            f"Sample ratio mismatch ({_fmt_p(srm_p)}): variant sizes {dict(zip(levels, observed.tolist(), strict=True))} "
            f"differ from {plan} more than chance allows. Assignment or logging may be broken; "
            "do not trust the lift until this is explained."
        )
    mde = float((z_crit + stats.norm.ppf(TARGET_POWER)) * max(ses))
    mde_rel = mde / abs(float(c.mean())) if c.mean() != 0 else None
    if not any(r.significant for r in rows):
        rel_txt = f" ({mde_rel:.1%} relative)" if mde_rel is not None else ""
        notes.append(
            f"No significant difference. With these sample sizes the test detects an absolute lift of about {mde:.4g}"
            f"{rel_txt} 80% of the time; a smaller true effect could easily go unseen, so this is not evidence of no effect."
        )
    if binary:
        c_lo, c_hi = proportion_confint(int(c.sum()), len(c), alpha=alpha, method="wilson")
    else:
        half = stats.t.ppf(1 - alpha / 2, len(c) - 1) * c.std(ddof=1) / np.sqrt(len(c))
        c_lo, c_hi = c.mean() - half, c.mean() + half
    return ABTestResult(
        metric_kind="binary" if kind_binary else "continuous", control=ctrl, control_n=len(c),
        control_mean=float(c.mean()), control_ci=(float(c_lo), float(c_hi)), variants=rows, srm_p_value=srm_p,
        srm_detected=srm, expected_split=split, mde_abs=mde, mde_rel=mde_rel, alpha=alpha,
        cuped=covariate_col is not None, cuped_covariate=covariate_col, variance_reduction=variance_reduction,
        notes=notes,
    )

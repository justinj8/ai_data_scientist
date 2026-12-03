"""A/B test readout: lift with CI, Holm-adjusted p-values, sample-ratio check, power and minimum detectable effect.

- Binary metrics (values in {0, 1}): two-proportion z-test (pooled SE for the p-value, unpooled Wald CI for the lift).
- Continuous metrics: Welch t-test and Welch CI.
- Several treatments are compared with the control and Holm-adjusted.
"""

from __future__ import annotations

import re
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel
from scipy import stats
from statsmodels.stats.multitest import multipletests
from statsmodels.stats.proportion import proportion_confint

from adsci.analytics.stats import _fmt_p, _welch_ci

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
    p_value: float
    p_adjusted: float
    significant: bool


class ABTestResult(BaseModel):
    metric_kind: Literal["binary", "continuous"]
    control: str
    control_n: int
    control_mean: float
    variants: list[VariantResult]
    srm_p_value: float
    srm_detected: bool
    power: float
    mde_abs: float
    alpha: float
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


def _power(effect: float, se: float, alpha: float) -> float:
    if se <= 0:
        return 1.0 if effect != 0 else alpha
    z, shift = stats.norm.ppf(1 - alpha / 2), abs(effect) / se
    return float(stats.norm.cdf(shift - z) + stats.norm.cdf(-shift - z))


def ab_test(
    df: pd.DataFrame, variant_col: str, metric_col: str, control: str | None = None, alpha: float = 0.05
) -> ABTestResult:
    """Read out an experiment: each treatment variant against the control on ``metric_col``."""
    data = df[[variant_col, metric_col]].dropna().copy()
    data[variant_col] = data[variant_col].astype(str)
    levels = sorted(data[variant_col].unique())
    if not MIN_VARIANTS <= len(levels) <= MAX_VARIANTS:
        raise ValueError(f"'{variant_col}' needs 2 to 4 variants; found {len(levels)}.")
    counts = data[variant_col].value_counts()
    ctrl = _pick_control(levels, counts, control)

    binary = _is_binary(data[metric_col])
    y = data[metric_col].astype(float)
    groups = {lv: y[data[variant_col] == lv].to_numpy() for lv in levels}
    if min(len(v) for v in groups.values()) < 2:
        raise ValueError("Each variant needs at least 2 rows with a non-null metric.")
    c = groups[ctrl]
    z_crit = stats.norm.ppf(1 - alpha / 2)
    notes: list[str] = []

    rows, raw_p, powers, ses = [], [], [], []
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
            se_eff = se_unpool
        else:
            res = stats.ttest_ind(t, c, equal_var=False)
            p = float(res.pvalue)
            ci = _welch_ci(t, c, level=1 - alpha)
            se_pool = se_eff = float(np.sqrt(t.var(ddof=1) / len(t) + c.var(ddof=1) / len(c)))
            tcrit = stats.t.ppf(1 - alpha / 2, len(t) - 1)
            half = tcrit * t.std(ddof=1) / np.sqrt(len(t))
            lo, hi = t.mean() - half, t.mean() + half
        raw_p.append(p)
        powers.append(_power(diff, se_eff, alpha))
        ses.append(se_pool)
        rel = diff / float(c.mean()) if c.mean() != 0 else None
        rows.append(VariantResult(
            variant=lv, n=len(t), mean=float(t.mean()), ci_low=float(lo), ci_high=float(hi), abs_lift=diff,
            abs_lift_ci=(float(ci[0]), float(ci[1])), rel_lift=rel, p_value=p, p_adjusted=p, significant=p < alpha,
        ))

    if len(rows) > 1:
        adj = multipletests(raw_p, method="holm")[1]
        for r, pa in zip(rows, adj, strict=True):
            r.p_adjusted = float(pa)
            r.significant = bool(pa < alpha)
        notes.append("p-values are Holm-adjusted for comparing several variants with the control.")

    observed = np.array([len(groups[lv]) for lv in levels])
    srm_p = float(stats.chisquare(observed).pvalue)
    srm = srm_p < SRM_ALPHA
    if srm:
        notes.append(
            f"Sample ratio mismatch ({_fmt_p(srm_p)}): variant sizes {dict(zip(levels, observed.tolist(), strict=True))} "
            "differ from an equal split more than chance allows. Assignment or logging may be broken; "
            "do not trust the lift until this is explained."
        )
    mde = float((z_crit + stats.norm.ppf(TARGET_POWER)) * max(ses))
    power = float(min(powers))
    if not any(r.significant for r in rows):
        notes.append(
            f"No significant difference. At this sample size the test is powered ({power:.0%}) for the observed lift "
            f"and reliably detects an absolute lift of about {mde:.4g} at 80% power."
        )
    return ABTestResult(
        metric_kind="binary" if binary else "continuous", control=ctrl, control_n=len(c),
        control_mean=float(c.mean()), variants=rows, srm_p_value=srm_p, srm_detected=srm, power=power,
        mde_abs=mde, alpha=alpha, notes=notes,
    )

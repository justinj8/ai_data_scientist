"""Assumption-aware hypothesis tests that always report effect sizes.

Test selection:
- Two groups: a test of means is used when each group is roughly normal (Shapiro-Wilk, skipped for n > 5000) or
  large enough for the CLT by Cochran's rule (n > 25 * skewness^2, and n >= 30). Student's t when Levene finds equal
  variances, Welch's t otherwise. Otherwise Mann-Whitney U, reported with the Hodges-Lehmann shift and its CI so the
  interval matches the test. When both kinds of test are valid but disagree, a warning says so.
- Three or more groups: one-way ANOVA or Welch ANOVA with Holm-corrected pairwise Welch tests, or Kruskal-Wallis
  with Dunn's post-hoc test (Holm-corrected).
- Two categorical variables: chi-square test of independence (Fisher's exact for sparse 2x2 tables).
- Two numeric variables: Pearson (both roughly normal) or Spearman correlation, with a Fisher-z CI.
"""

from __future__ import annotations

import itertools

import numpy as np
import pandas as pd
from pydantic import BaseModel
from scipy import stats
from statsmodels.stats.oneway import anova_oneway

SHAPIRO_MAX_N = 5000
MAX_GROUPS = 50
SMALL_N = 20
CLT_MIN_N = 30
HL_MAX_N = 3000  # per group: Hodges-Lehmann uses all n*m pairwise differences, so larger groups are subsampled


class AssumptionCheck(BaseModel):
    name: str
    passed: bool
    detail: str


class GroupSummary(BaseModel):
    n: int
    mean: float
    median: float
    std: float


class PairwiseResult(BaseModel):
    a: str
    b: str
    p_value: float
    p_adjusted: float
    mean_diff: float
    method: str = "Welch t-test"


class StatTestResult(BaseModel):
    test: str
    statistic: float
    p_value: float
    effect_size: float | None = None
    effect_size_name: str | None = None
    effect_magnitude: str | None = None
    ci: tuple[float, float] | None = None
    ci_label: str | None = None
    n: int
    groups: dict[str, GroupSummary] | None = None
    posthoc: list[PairwiseResult] = []
    assumptions: list[AssumptionCheck] = []
    warnings: list[str] = []
    interpretation: str = ""


def holm_adjust(p_values) -> np.ndarray:
    """Holm-Bonferroni adjusted p-values, in the input order (the same numbers as statsmodels'
    ``multipletests(method="holm")``). Computed here because that function forces a full garbage collection on every
    call, which holds the GIL and stalls the server for every other request while it runs."""
    p = np.asarray(p_values, dtype=float)
    m = p.size
    if m == 0:
        return p
    order = np.argsort(p)
    stepped = np.maximum.accumulate(np.minimum((m - np.arange(m)) * p[order], 1.0))
    out = np.empty(m)
    out[order] = stepped
    return out


def _fmt_p(p: float) -> str:
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


def _magnitude(name: str, value: float) -> str:
    v = abs(value)
    cuts = {
        "Cohen's d": (0.2, 0.5, 0.8),
        "rank-biserial correlation": (0.1, 0.3, 0.5),
        "Cramér's V": (0.1, 0.3, 0.5),
        "correlation": (0.1, 0.3, 0.5),
        "eta squared": (0.01, 0.06, 0.14),
        "epsilon squared": (0.01, 0.06, 0.14),
    }.get(name, (0.1, 0.3, 0.5))
    return "negligible" if v < cuts[0] else "small" if v < cuts[1] else "medium" if v < cuts[2] else "large"


def _normality(x: np.ndarray, label: str) -> AssumptionCheck:
    if len(x) < 3:
        return AssumptionCheck(name="normality", passed=False, detail=f"{label}: too few values to check")
    if len(x) > SHAPIRO_MAX_N:
        ok = _clt_ok(x)
        return AssumptionCheck(
            name="normality", passed=ok,
            detail=f"{label}: n={len(x)} > {SHAPIRO_MAX_N}; " + (
                "the mean is ~normal (CLT)" if ok else "too heavy-tailed for the CLT at this size (Cochran's rule)"),
        )
    p = stats.shapiro(x).pvalue
    return AssumptionCheck(name="normality", passed=p >= 0.05, detail=f"{label}: Shapiro-Wilk {_fmt_p(p)}")


def _clt_ok(x: np.ndarray) -> bool:
    """Cochran's rule of thumb: the sample mean is close enough to normal when n > 25 * skewness^2 (and n >= 30)."""
    if len(x) < CLT_MIN_N:
        return False
    g1 = float(stats.skew(x)) if np.ptp(x) > 0 else 0.0
    return len(x) > 25 * g1**2


def hodges_lehmann(a: np.ndarray, b: np.ndarray, level: float = 0.95, seed: int = 0) -> tuple[float, float, float]:
    """Hodges-Lehmann estimate of the location shift (a - b): the median of all pairwise differences, with the
    distribution-free CI that inverts the Mann-Whitney test (normal approximation for the critical rank)."""
    rng = np.random.default_rng(seed)
    if len(a) > HL_MAX_N:
        a = rng.choice(a, HL_MAX_N, replace=False)
    if len(b) > HL_MAX_N:
        b = rng.choice(b, HL_MAX_N, replace=False)
    n, m = len(a), len(b)
    d = np.sort(np.subtract.outer(a, b).ravel())
    est = float(np.median(d))
    z = stats.norm.ppf(0.5 + level / 2)
    # The C-th order statistic counting from 1 (Hollander & Wolfe), so index C - 1 from 0.
    k = int(round(n * m / 2 - z * np.sqrt(n * m * (n + m + 1) / 12))) - 1
    k = min(max(k, 0), len(d) - 1)
    return est, float(d[k]), float(d[len(d) - 1 - k])


def dunn_test(groups: dict[str, np.ndarray]) -> list[tuple[str, str, float]]:
    """Dunn's test: pairwise comparisons of mean ranks after Kruskal-Wallis, with the tie correction.
    Returns (a, b, raw two-sided p) for each pair; adjust them for multiplicity."""
    keys = list(groups)
    all_v = np.concatenate([groups[k] for k in keys])
    ranks = stats.rankdata(all_v)
    n = len(all_v)
    _, counts = np.unique(all_v, return_counts=True)
    tie = float((counts**3 - counts).sum()) / (12 * (n - 1)) if n > 1 else 0.0
    mean_rank, sizes, i = {}, {}, 0
    for k in keys:
        size = len(groups[k])
        mean_rank[k], sizes[k] = float(ranks[i:i + size].mean()), size
        i += size
    out = []
    for ka, kb in itertools.combinations(keys, 2):
        se = np.sqrt((n * (n + 1) / 12 - tie) * (1 / sizes[ka] + 1 / sizes[kb]))
        zab = (mean_rank[ka] - mean_rank[kb]) / se if se > 0 else 0.0
        out.append((ka, kb, float(2 * stats.norm.sf(abs(zab)))))
    return out


def _summaries(groups: dict[str, np.ndarray]) -> dict[str, GroupSummary]:
    return {
        k: GroupSummary(n=len(v), mean=float(np.mean(v)), median=float(np.median(v)),
                        std=float(np.std(v, ddof=1)) if len(v) > 1 else 0.0)
        for k, v in groups.items()
    }


def _welch_ci(a: np.ndarray, b: np.ndarray, level: float = 0.95) -> tuple[float, float]:
    va, vb = a.var(ddof=1) / len(a), b.var(ddof=1) / len(b)
    se = np.sqrt(va + vb)
    df = (va + vb) ** 2 / (va**2 / (len(a) - 1) + vb**2 / (len(b) - 1))
    t = stats.t.ppf(0.5 + level / 2, df)
    d = a.mean() - b.mean()
    return float(d - t * se), float(d + t * se)


def compare_groups(df: pd.DataFrame, value: str, group: str, alpha: float = 0.05) -> StatTestResult:
    """Compare a numeric ``value`` across the levels of ``group``."""
    data = df[[value, group]].dropna()
    groups = {str(k): v[value].astype(float).to_numpy() for k, v in data.groupby(group, sort=True)}
    if len(groups) < 2:
        raise ValueError(f"'{group}' needs at least two groups with data; found {len(groups)}.")
    if len(groups) > MAX_GROUPS:
        raise ValueError(
            f"'{group}' has too many groups ({len(groups)}; the limit is {MAX_GROUPS}). It may be an identifier. "
            "Compare a few groups, or the top N by size, by filtering in SQL."
        )
    warns: list[str] = []
    small = [k for k, v in groups.items() if len(v) < SMALL_N]
    if small:
        warns.append(f"Small sample in group(s) {', '.join(small)} (n < {SMALL_N}); results are less reliable.")
    checks = [_normality(v, f"{group}={k}") for k, v in groups.items()]
    normal = all(c.passed for c in checks)
    clt = all(_clt_ok(v) for v in groups.values())
    if not normal and clt:
        checks.append(AssumptionCheck(
            name="large-sample normality of the mean", passed=True,
            detail=f"every group meets Cochran's rule (n > 25 x skewness^2, n >= {CLT_MIN_N}), so a test of means is valid",
        ))
    means_ok = normal or clt
    lev_p = stats.levene(*groups.values()).pvalue
    checks.append(AssumptionCheck(name="equal variances", passed=lev_p >= 0.05, detail=f"Levene {_fmt_p(lev_p)}"))
    equal_var = lev_p >= 0.05
    summaries = _summaries(groups)
    n = int(sum(len(v) for v in groups.values()))

    if len(groups) == 2:
        (ka, a), (kb, b) = groups.items()
        mw = stats.mannwhitneyu(a, b, alternative="two-sided")
        if means_ok:
            res = stats.ttest_ind(a, b, equal_var=equal_var)
            name = "Student t-test" if equal_var else "Welch t-test"
            pooled = np.sqrt(((len(a) - 1) * a.var(ddof=1) + (len(b) - 1) * b.var(ddof=1)) / (len(a) + len(b) - 2))
            eff, eff_name = float((a.mean() - b.mean()) / pooled) if pooled > 0 else 0.0, "Cohen's d"
            stat, p = float(res.statistic), float(res.pvalue)
            ci, ci_label = _welch_ci(a, b), f"95% CI of mean difference ({ka} - {kb})"
            if (p < alpha) != (float(mw.pvalue) < alpha):
                warns.append(
                    f"The rank-based Mann-Whitney test disagrees ({_fmt_p(float(mw.pvalue))}): "
                    "the means and the typical values tell different stories, often because of a few extreme values."
                )
        else:
            name = "Mann-Whitney U"
            eff, eff_name = float(2 * mw.statistic / (len(a) * len(b)) - 1), "rank-biserial correlation"
            stat, p = float(mw.statistic), float(mw.pvalue)
            if len(np.unique(np.concatenate([a, b]))) <= 10:
                # Heavily tied values (0/1 flags, ratings): a location shift is degenerate (often exactly 0), so
                # give the CI of the difference in means, which for 0/1 is the difference in proportions.
                ci, ci_label = _welch_ci(a, b), f"95% CI of mean difference ({ka} - {kb})"
            else:
                shift, lo, hi = hodges_lehmann(a, b)
                ci, ci_label = (lo, hi), f"95% CI of the Hodges-Lehmann shift ({ka} - {kb}; estimate {shift:.4g})"
                if max(len(a), len(b)) > HL_MAX_N:
                    warns.append(f"The Hodges-Lehmann CI is estimated from a random subsample of {HL_MAX_N:,} rows "
                                 "per group.")
        result = StatTestResult(
            test=name, statistic=stat, p_value=p, effect_size=eff, effect_size_name=eff_name,
            effect_magnitude=_magnitude(eff_name, eff), ci=ci,
            ci_label=ci_label, n=n, groups=summaries, assumptions=checks,
            warnings=warns,
        )
        sig = p < alpha
        center = "mean" if means_ok else "median"
        ca, cb = (a.mean(), b.mean()) if means_ok else (np.median(a), np.median(b))
        result.interpretation = (
            f"The difference in {value} between {group}={ka} ({center} {ca:.4g}) and {group}={kb} "
            f"({center} {cb:.4g}) is {'statistically significant' if sig else 'not statistically significant'} "
            f"({name}, {_fmt_p(p)}; {eff_name} = {eff:.3f}, {result.effect_magnitude} effect). "
            + ("" if sig else "There is no evidence of a difference at this sample size. ")
            + "This is an association in observational data, not proof of cause and effect."
        )
        return result

    values = list(groups.values())
    all_v = np.concatenate(values)
    pairs = list(itertools.combinations(groups, 2))
    if means_ok:
        if equal_var:
            res = stats.f_oneway(*values)
            name, stat, p = "One-way ANOVA", float(res.statistic), float(res.pvalue)
        else:
            res = anova_oneway(values, use_var="unequal")
            name, stat, p = "Welch ANOVA", float(res.statistic), float(res.pvalue)
        ss_between = sum(len(v) * (v.mean() - all_v.mean()) ** 2 for v in values)
        ss_total = ((all_v - all_v.mean()) ** 2).sum()
        eff, eff_name = float(ss_between / ss_total) if ss_total else 0.0, "eta squared"
        raw = [float(stats.ttest_ind(groups[ka], groups[kb], equal_var=False).pvalue) for ka, kb in pairs]
        method = "Welch t-test"
    else:
        res = stats.kruskal(*values)
        name, stat, p = "Kruskal-Wallis H", float(res.statistic), float(res.pvalue)
        eff, eff_name = float(stat * (n + 1) / (n**2 - 1)), "epsilon squared"
        raw = [pp for _, _, pp in dunn_test(groups)]
        method = "Dunn's test"
    adjusted = holm_adjust(raw)
    posthoc = [
        PairwiseResult(a=ka, b=kb, p_value=pr, p_adjusted=float(pa), method=method,
                       mean_diff=float(groups[ka].mean() - groups[kb].mean()))
        for (ka, kb), pr, pa in zip(pairs, raw, adjusted, strict=True)
    ]
    sig = p < alpha
    sig_pairs = [f"{x.a} vs {x.b}" for x in posthoc if x.p_adjusted < alpha]
    result = StatTestResult(
        test=name, statistic=stat, p_value=p, effect_size=eff, effect_size_name=eff_name,
        effect_magnitude=_magnitude(eff_name, eff), n=n, groups=summaries, posthoc=posthoc,
        assumptions=checks, warnings=warns,
    )
    result.interpretation = (
        f"{value} {'differs' if sig else 'does not differ'} significantly across {group} "
        f"({name}, {_fmt_p(p)}; {eff_name} = {eff:.3f}, {result.effect_magnitude} effect). "
        + (f"Holm-corrected pairwise differences ({posthoc[0].method}): {', '.join(sig_pairs) or 'none'}. " if sig else "")
        + "This is an association in observational data, not proof of cause and effect."
    )
    return result


def _is_categorical(s: pd.Series) -> bool:
    return (
        pd.api.types.is_bool_dtype(s)
        or not pd.api.types.is_numeric_dtype(s)
        or s.nunique(dropna=True) <= 2
    )


def _fisher_ci(r: float, n: int) -> tuple[float, float]:
    if n <= 3 or abs(r) >= 1:
        return (float(r), float(r))
    z, se = np.arctanh(r), 1 / np.sqrt(n - 3)
    return float(np.tanh(z - 1.96 * se)), float(np.tanh(z + 1.96 * se))


def association_test(df: pd.DataFrame, x: str, y: str, alpha: float = 0.05) -> StatTestResult:
    """Test the association between two columns, choosing the test from their types."""
    data = df[[x, y]].dropna()
    cx, cy = _is_categorical(data[x]), _is_categorical(data[y])
    if cx and cy:
        for col in (x, y):
            levels = data[col].nunique()
            if levels > MAX_GROUPS:
                raise ValueError(
                    f"'{col}' has too many categories ({levels}; the limit is {MAX_GROUPS}). It may be an identifier. "
                    "Group rare levels into 'Other' in SQL, or pick a coarser column."
                )
        table = pd.crosstab(data[x], data[y])
        chi2, p, dof, expected = stats.chi2_contingency(table)
        # Cramér's V is defined on the uncorrected statistic: Yates' continuity correction (applied to 2x2
        # tables for the p-value) would understate it, so a perfect 2x2 association would not reach 1.
        chi2_v = float(stats.chi2_contingency(table, correction=False)[0])
        warns = []
        if table.shape == (2, 2) and (expected < 5).any():
            name = "Fisher's exact test"
            stat, p = stats.fisher_exact(table.to_numpy())
            stat = float(stat)
        else:
            name, stat = "Chi-square test of independence", float(chi2)
            if (expected < 5).mean() > 0.2:
                warns.append("More than 20% of expected cell counts are below 5; the chi-square approximation may be poor.")
        n = int(table.to_numpy().sum())
        k = min(table.shape) - 1
        v = float(np.sqrt(chi2_v / (n * k))) if n and k else 0.0
        sig = p < alpha
        r = StatTestResult(
            test=name, statistic=stat, p_value=float(p), effect_size=v, effect_size_name="Cramér's V",
            effect_magnitude=_magnitude("Cramér's V", v), n=n, warnings=warns,
            assumptions=[AssumptionCheck(name="expected counts >= 5", passed=bool((expected >= 5).all()),
                                         detail=f"min expected count {expected.min():.1f}")],
        )
        r.interpretation = (
            f"The association between {x} and {y} is "
            f"{'statistically significant' if sig else 'not statistically significant'} "
            f"({name}, {_fmt_p(p)}; Cramér's V = {v:.3f}, {r.effect_magnitude}). "
            + ("" if sig else f"There is no evidence that {y} varies with {x}. ")
            + "This is an association, not proof of cause and effect."
        )
        return r
    if cx != cy:
        num, cat = (y, x) if cx else (x, y)
        return compare_groups(data, num, cat, alpha)

    a, b = data[x].astype(float).to_numpy(), data[y].astype(float).to_numpy()
    checks = [_normality(a, x), _normality(b, y)]
    if all(c.passed for c in checks):
        res = stats.pearsonr(a, b)
        name = "Pearson correlation"
    else:
        res = stats.spearmanr(a, b)
        name = "Spearman correlation"
    rho, p = float(res.statistic), float(res.pvalue)
    sig = p < alpha
    r = StatTestResult(
        test=name, statistic=rho, p_value=p, effect_size=rho, effect_size_name="correlation",
        effect_magnitude=_magnitude("correlation", rho), ci=_fisher_ci(rho, len(a)), ci_label="95% CI of correlation",
        n=len(a), assumptions=checks,
    )
    r.interpretation = (
        f"{x} and {y} have a {r.effect_magnitude} {'positive' if rho > 0 else 'negative'} correlation "
        f"({name} r = {rho:.3f}, {_fmt_p(p)}), which is "
        f"{'statistically significant' if sig else 'not statistically significant'}. "
        "Correlation does not establish cause and effect."
    )
    return r

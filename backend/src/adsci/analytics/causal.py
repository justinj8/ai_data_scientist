"""Causal effect estimates from observational data, each with the checks its assumptions need.

Three designs, for three shapes of data:

- ``diff_in_diff``: a treated group and a comparison group, observed before and after a change that reached only
  the treated group. The effect is the treated group's change minus the comparison group's change, from a two-way
  regression (``outcome ~ treated + post + treated:post`` plus any covariates) with standard errors clustered by
  unit when a unit column is given, else robust (HC3). The key assumption, parallel trends, is checked on the
  pre-period: a test for a difference in trend before the change, and the treated-minus-comparison gap per period.
- ``propensity_weighting``: a treatment that some rows received and others didn't, with the covariates that drove
  who got it. A logistic model gives each row's propensity; the effect is estimated by inverse propensity
  weighting and by the doubly robust AIPW estimator (consistent if either the propensity model or the outcome
  model is right), with its influence-function CI. Checks: overlap (how many rows have propensities near 0 or 1,
  trimmed outside [0.01, 0.99]), covariate balance before and after weighting (standardized mean differences),
  and the effective sample size of the weights.
- ``interrupted_time_series``: one series and a date when something changed. A segmented regression with the
  pre-period's trend (and month or weekday effects when the series is long enough) gives the level change and the
  slope change, with autocorrelation-robust (Newey-West) errors. The counterfactual is the pre-period's model
  carried forward; the cumulative effect is the actual minus the counterfactual, with a CI. Check: a placebo
  intervention halfway through the pre-period, which should find nothing.

Every result says which assumption it rests on. None of them can rule out a confounder that wasn't measured.
"""

from __future__ import annotations

import warnings
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel
from scipy import stats

MAX_LEVELS = 20
TRIM = 0.01
SMD_WARN = 0.1


def _p_text(p: float) -> str:
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


def _g(v: float) -> str:
    return f"{v:,.0f}" if abs(v) >= 10_000 else f"{v:.4g}"


def _design(df: pd.DataFrame, cols: list[str]) -> tuple[pd.DataFrame, list[str]]:
    """Numeric design columns for ``cols``: numbers as they are, categories one-hot against their most common
    level (levels beyond the top ``MAX_LEVELS`` pooled into "(other)"). Returns the frame and notes."""
    parts: list[pd.DataFrame] = []
    notes: list[str] = []
    for c in cols:
        s = df[c]
        if pd.api.types.is_bool_dtype(s):
            parts.append(s.astype(float).rename(c).to_frame())
        elif pd.api.types.is_numeric_dtype(s):
            parts.append(s.astype(float).rename(c).to_frame())
        elif pd.api.types.is_datetime64_any_dtype(s):
            raise ValueError(f"Covariate '{c}' is a date; use a numeric or categorical version of it.")
        else:
            s = s.astype(str)
            top = s.value_counts().index[:MAX_LEVELS]
            if s.nunique() > MAX_LEVELS:
                notes.append(f"'{c}' has {s.nunique()} levels; all but the {MAX_LEVELS} most common are pooled.")
                s = s.where(s.isin(top), "(other)")
            dummies = pd.get_dummies(s, prefix=c, prefix_sep="=", dtype=float)
            ref = f"{c}={s.value_counts().index[0]}"
            parts.append(dummies.drop(columns=[ref]))
    if not parts:
        return pd.DataFrame(index=df.index), notes
    out = pd.concat(parts, axis=1)
    keep = [c for c in out.columns if out[c].std(ddof=0) > 0]
    return out[keep], notes


def _binary(s: pd.Series, treated_value) -> pd.Series:
    """A 0/1 treatment indicator from a column and the value that marks treatment."""
    if treated_value is not None:
        return (s.astype(str) == str(treated_value)).astype(float)
    vals = s.dropna().unique()
    if len(vals) != 2:
        raise ValueError(f"'{s.name}' has {len(vals)} distinct values; say which value marks the treated rows.")
    if pd.api.types.is_bool_dtype(s):
        return s.astype(float)
    numeric = pd.to_numeric(pd.Series(vals), errors="coerce")
    if numeric.notna().all() and set(numeric.astype(float)) == {0.0, 1.0}:
        return pd.to_numeric(s).astype(float)
    raise ValueError(f"'{s.name}' isn't 0/1; say which of its values ({vals[0]!r}, {vals[1]!r}) marks treatment.")


# ---------------------------------------------------------------- difference in differences


class DiDCell(BaseModel):
    group: Literal["treated", "comparison"]
    period: Literal["before", "after"]
    mean: float
    n: int


class DiDPeriod(BaseModel):
    period: str
    gap: float  # treated mean minus comparison mean
    ci_low: float | None
    ci_high: float | None
    post: bool


class DiDResult(BaseModel):
    outcome: str
    effect: float
    ci_low: float
    ci_high: float
    p_value: float
    rel_effect: float | None  # effect / the treated group's counterfactual after-mean
    se_kind: str
    cells: list[DiDCell]
    periods: list[DiDPeriod]
    pretrend_p: float | None
    pre_periods: int
    n: int
    n_units: int | None
    covariates: list[str]
    warnings: list[str] = []
    interpretation: str = ""


def _period_labels(t: pd.Series) -> tuple[pd.Series, bool]:
    """Sortable period labels: dates bucketed to months when there are many distinct days, else as they are."""
    if pd.api.types.is_datetime64_any_dtype(t):
        if t.dt.normalize().nunique() > 60:
            return t.dt.to_period("M").dt.to_timestamp(), True
        return t.dt.normalize(), True
    return t, False


def diff_in_diff(
    df: pd.DataFrame,
    outcome: str,
    group_col: str,
    time_col: str,
    post_start,
    treated_value=None,
    covariates: list[str] | None = None,
    unit_col: str | None = None,
) -> DiDResult:
    """Difference in differences with a parallel-trends check. ``post_start`` is the first time value after the
    change (a date or a number in ``time_col``); ``treated_value`` marks the treated group in ``group_col``."""
    import statsmodels.api as sm

    covariates = list(covariates or [])
    cols = [outcome, group_col, time_col, *covariates] + ([unit_col] if unit_col else [])
    d = df[list(dict.fromkeys(cols))].dropna().copy()
    warns: list[str] = []
    if len(d) < len(df):
        warns.append(f"{len(df) - len(d):,} rows with missing values were left out.")
    d[outcome] = pd.to_numeric(d[outcome], errors="coerce")
    d = d.dropna(subset=[outcome])
    t = d[time_col]
    if not pd.api.types.is_numeric_dtype(t):
        parsed = pd.to_datetime(t, errors="coerce")
        if parsed.notna().mean() > 0.9:
            t = parsed
    is_date = pd.api.types.is_datetime64_any_dtype(t)
    cut = pd.Timestamp(post_start) if is_date else float(post_start)
    d["_treated"] = _binary(d[group_col], treated_value)
    d["_post"] = (t >= cut).astype(float)
    labels, _ = _period_labels(t)
    d["_period"] = labels
    counts = d.groupby(["_treated", "_post"]).size()
    for key in [(1.0, 0.0), (1.0, 1.0), (0.0, 0.0), (0.0, 1.0)]:
        if counts.get(key, 0) == 0:
            g = "treated" if key[0] else "comparison"
            p = "after" if key[1] else "before"
            raise ValueError(f"No rows for the {g} group {p} {post_start}; difference in differences needs all four.")
    small = [f"{'treated' if k[0] else 'comparison'} {'after' if k[1] else 'before'} ({n})" for k, n in counts.items()
             if n < 30]
    if small:
        warns.append("Small cells: " + ", ".join(small) + ". The estimate is noisy.")

    X, notes = _design(d, covariates)
    warns += notes
    base = pd.DataFrame({"treated": d["_treated"], "post": d["_post"], "treated:post": d["_treated"] * d["_post"]},
                        index=d.index)
    Xf = sm.add_constant(pd.concat([base, X], axis=1), has_constant="add")
    y = d[outcome].astype(float)
    n_units = None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        if unit_col:
            groups = pd.factorize(d[unit_col])[0]
            n_units = int(groups.max() + 1)
            fit = sm.OLS(y, Xf).fit(cov_type="cluster", cov_kwds={"groups": groups})
            se_kind = f"clustered by {unit_col} ({n_units:,} units)"
            if n_units < 30:
                warns.append(f"Only {n_units} clusters: clustered errors can be too small with so few.")
        else:
            fit = sm.OLS(y, Xf).fit(cov_type="HC3")
            se_kind = "robust (HC3)"
            warns.append("No unit column was given, so errors assume rows are independent. If the same units "
                         "appear in many periods, pass unit_col for clustered errors.")
    effect = float(fit.params["treated:post"])
    lo, hi = (float(v) for v in fit.conf_int().loc["treated:post"])
    p = float(fit.pvalues["treated:post"])

    cells = []
    means = d.groupby(["_treated", "_post"])[outcome].agg(["mean", "size"])
    for (tr, po), row in means.iterrows():
        cells.append(DiDCell(group="treated" if tr else "comparison", period="after" if po else "before",
                             mean=float(row["mean"]), n=int(row["size"])))
    m = {(c.group, c.period): c.mean for c in cells}
    counterfactual = m[("treated", "before")] + (m[("comparison", "after")] - m[("comparison", "before")])
    rel = effect / counterfactual if counterfactual else None

    # The gap per period, with a Welch CI, and a pre-period test for a difference in trend.
    periods: list[DiDPeriod] = []
    for per, g in d.groupby("_period", sort=True):
        a, b = g.loc[g["_treated"] == 1, outcome], g.loc[g["_treated"] == 0, outcome]
        if not len(a) or not len(b):
            continue
        gap = float(a.mean() - b.mean())
        # One row per group and period (data already summarized) still has a gap, just no CI.
        se = float(np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))) if min(len(a), len(b)) >= 2 else 0.0
        label = pd.Timestamp(per).strftime("%Y-%m-%d") if is_date else f"{per}"
        periods.append(DiDPeriod(period=label, gap=gap, ci_low=gap - 1.96 * se if se else None,
                                 ci_high=gap + 1.96 * se if se else None, post=bool(g["_post"].iloc[0])))
    pre = d[d["_post"] == 0]
    pre_periods = int(pre["_period"].nunique())
    pretrend_p = None
    if pre_periods >= 3:
        rank = {v: i for i, v in enumerate(sorted(pre["_period"].unique()))}
        tt = pre["_period"].map(rank).astype(float)
        Xp = sm.add_constant(pd.DataFrame({"treated": pre["_treated"], "trend": tt, "treated:trend": pre["_treated"] * tt},
                                          index=pre.index))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            if unit_col:
                pfit = sm.OLS(pre[outcome].astype(float), Xp).fit(
                    cov_type="cluster", cov_kwds={"groups": pd.factorize(pre[unit_col])[0]})
            else:
                pfit = sm.OLS(pre[outcome].astype(float), Xp).fit(cov_type="HC3")
        pretrend_p = float(pfit.pvalues["treated:trend"])
        if pretrend_p < 0.05:
            warns.append(f"Parallel trends look doubtful: before the change, the groups' trends differed "
                         f"({_p_text(pretrend_p)}). The estimate may mix the effect with a trend that was already "
                         "there.")
    else:
        warns.append(f"Only {pre_periods} period(s) before the change, so parallel trends can't be checked. "
                     "Treat the estimate with caution.")
    if set(d[outcome].unique()) <= {0, 1}:
        warns.append("The outcome is 0/1, so the effect is a difference in rates (a linear probability model).")

    word = "rose" if effect > 0 else "fell"
    sig = "statistically significant" if p < 0.05 else "not statistically significant"
    interp = (f"Relative to the comparison group, {outcome} in the treated group {word} by {_g(abs(effect))} after the "
              f"change (95% CI {_g(lo)} to {_g(hi)}, {_p_text(p)}; {sig})")
    if rel is not None:
        interp += f", {rel:+.1%} against what it would have been without the change"
    interp += (". This is a causal estimate only if the two groups would have moved in parallel without the change, "
               "and nothing else changed for just one of them at the same time.")
    return DiDResult(outcome=outcome, effect=effect, ci_low=lo, ci_high=hi, p_value=p, rel_effect=rel,
                     se_kind=se_kind, cells=cells, periods=periods, pretrend_p=pretrend_p, pre_periods=pre_periods,
                     n=len(d), n_units=n_units, covariates=covariates, warnings=warns, interpretation=interp)


# ---------------------------------------------------------------- propensity weighting


class Balance(BaseModel):
    covariate: str
    smd_before: float
    smd_after: float


class PropensityResult(BaseModel):
    outcome: str
    treatment: str
    estimand: Literal["ate", "att"]
    effect: float  # AIPW (doubly robust)
    ci_low: float
    ci_high: float
    p_value: float
    ipw_effect: float
    naive_diff: float
    rel_effect: float | None
    treated_mean: float
    control_mean: float  # weighted: the counterfactual mean
    n: int
    n_treated: int
    n_trimmed: int
    ess_treated: float
    ess_control: float
    balance: list[Balance]
    propensity_hist: dict[str, list[list[float]]]  # group -> [[bin centre, share], ...]
    warnings: list[str] = []
    interpretation: str = ""


def _smd(x: np.ndarray, t: np.ndarray, w: np.ndarray | None = None) -> float:
    w = np.ones_like(x) if w is None else w
    a, b = t == 1, t == 0
    ma, mb = np.average(x[a], weights=w[a]), np.average(x[b], weights=w[b])
    va, vb = np.var(x[a]), np.var(x[b])  # unweighted pooled SD, so before and after share a scale
    sd = np.sqrt((va + vb) / 2)
    return float((ma - mb) / sd) if sd > 0 else 0.0


def _ess(w: np.ndarray) -> float:
    return float(w.sum() ** 2 / (w**2).sum()) if len(w) else 0.0


def propensity_weighting(
    df: pd.DataFrame,
    outcome: str,
    treatment: str,
    covariates: list[str],
    treated_value=None,
    estimand: Literal["ate", "att"] = "ate",
) -> PropensityResult:
    """The effect of a treatment, adjusting for the covariates that drove who received it."""
    from sklearn.linear_model import LinearRegression, LogisticRegression

    if not covariates:
        raise ValueError("Name the covariates that influenced who was treated; without them there is nothing to adjust for.")
    if treatment in covariates or outcome in covariates:
        raise ValueError("The outcome and the treatment can't also be covariates.")
    d = df[list(dict.fromkeys([outcome, treatment, *covariates]))].dropna().copy()
    warns: list[str] = []
    if len(d) < len(df):
        warns.append(f"{len(df) - len(d):,} rows with missing values were left out.")
    y = pd.to_numeric(d[outcome], errors="coerce")
    ok = y.notna()
    d, y = d[ok], y[ok].to_numpy(dtype=float)
    t = _binary(d[treatment], treated_value).to_numpy()
    X, notes = _design(d, covariates)
    warns += notes
    if X.shape[1] == 0:
        raise ValueError("None of the covariates vary, so there is nothing to adjust for.")
    n_t, n_c = int(t.sum()), int((1 - t).sum())
    if min(n_t, n_c) < 20:
        raise ValueError(f"Too few rows in one group ({n_t} treated, {n_c} not) to estimate an effect.")
    Xs = (X - X.mean()) / X.std(ddof=0)
    ps = LogisticRegression(C=1e4, max_iter=2000).fit(Xs, t).predict_proba(Xs)[:, 1]

    keep = (ps >= TRIM) & (ps <= 1 - TRIM)
    n_trimmed = int((~keep).sum())
    near = float(((ps < 0.05) | (ps > 0.95)).mean())
    if n_trimmed:
        warns.append(f"{n_trimmed:,} rows had propensities outside [{TRIM}, {1 - TRIM}] (almost certain to be "
                     "treated or not) and were left out: no comparable rows exist for them.")
    if near > 0.1:
        warns.append(f"Weak overlap: {near:.0%} of rows have propensities below 0.05 or above 0.95. The groups "
                     "differ a lot on the covariates, so the estimate leans on few comparable rows.")
    y, t, ps, Xk, Xsk = y[keep], t[keep], ps[keep], X[keep].to_numpy(), Xs[keep].to_numpy()
    n = len(y)

    # Weights: ATE 1/e and 1/(1-e); ATT 1 for treated and e/(1-e) for controls (normalized within group).
    if estimand == "ate":
        w = np.where(t == 1, 1 / ps, 1 / (1 - ps))
    else:
        w = np.where(t == 1, 1.0, ps / (1 - ps))
    mu_t = float(np.average(y[t == 1], weights=w[t == 1]))
    mu_c = float(np.average(y[t == 0], weights=w[t == 0]))
    ipw = mu_t - mu_c
    naive = float(y[t == 1].mean() - y[t == 0].mean())

    # AIPW: outcome models fitted within each group, combined with the propensities.
    binary_y = set(np.unique(y)) <= {0.0, 1.0}

    def fit_mu(mask):
        if binary_y and len(np.unique(y[mask])) == 2:
            m = LogisticRegression(C=1e4, max_iter=2000).fit(Xsk[mask], y[mask])
            return m.predict_proba(Xsk)[:, 1]
        return LinearRegression().fit(Xsk[mask], y[mask]).predict(Xsk)

    m1, m0 = fit_mu(t == 1), fit_mu(t == 0)
    if estimand == "ate":
        psi = m1 - m0 + t * (y - m1) / ps - (1 - t) * (y - m0) / (1 - ps)
        effect = float(psi.mean())
        se = float(psi.std(ddof=1) / np.sqrt(n))
    else:
        p_t = t.mean()
        psi = (t * (y - m0) - (1 - t) * ps / (1 - ps) * (y - m0)) / p_t
        effect = float(psi.mean())
        se = float(np.std(psi - effect * t / p_t, ddof=1) / np.sqrt(n))
    z = effect / se if se > 0 else 0.0
    p = float(2 * stats.norm.sf(abs(z)))
    lo, hi = effect - 1.96 * se, effect + 1.96 * se
    target_mean = float(np.average(y[t == 1])) if estimand == "att" else float(np.mean(m1 + t * (y - m1) / ps))
    counterfactual = target_mean - effect
    rel = effect / counterfactual if counterfactual else None

    balance = [Balance(covariate=c, smd_before=_smd(Xk[:, i], t), smd_after=_smd(Xk[:, i], t, w))
               for i, c in enumerate(X.columns)]
    balance.sort(key=lambda b: -abs(b.smd_before))
    bad = [b.covariate for b in balance if abs(b.smd_after) > SMD_WARN]
    if bad:
        warns.append(f"After weighting, {len(bad)} covariate(s) are still imbalanced (|SMD| > {SMD_WARN}): "
                     + ", ".join(bad[:5]) + ". The AIPW estimate adjusts for them through the outcome model, but "
                     "check the propensity model.")
    ess_t, ess_c = _ess(w[t == 1]), _ess(w[t == 0])
    if min(ess_t / max(n_t, 1), ess_c / max(n_c, 1)) < 0.2:
        warns.append(f"A few rows carry most of the weight (effective sample sizes {ess_t:,.0f} treated, "
                     f"{ess_c:,.0f} comparison). The estimate is fragile.")
    if abs(effect - ipw) > 2 * se and se > 0:
        warns.append(f"The weighting estimate ({_g(ipw)}) and the doubly robust estimate ({_g(effect)}) disagree; "
                     "one of the propensity or outcome models fits poorly.")

    bins = np.linspace(0, 1, 21)
    hist = {}
    for label, mask in (("treated", t == 1), ("comparison", t == 0)):
        counts, _ = np.histogram(ps[mask], bins=bins)
        hist[label] = [[round(float((bins[i] + bins[i + 1]) / 2), 3), round(float(c / max(mask.sum(), 1)), 4)]
                       for i, c in enumerate(counts)]

    who = "the treated rows" if estimand == "att" else "everyone"
    word = "higher" if effect > 0 else "lower"
    sig = "statistically significant" if p < 0.05 else "not statistically significant"
    interp = (f"Adjusting for {', '.join(covariates)}, {treatment} is estimated to make {outcome} {_g(abs(effect))} "
              f"{word} for {who} (doubly robust estimate, 95% CI {_g(lo)} to {_g(hi)}, {_p_text(p)}; {sig}). The raw "
              f"difference was {_g(naive)}.")
    interp += (" This is causal only if these covariates capture everything that affected both who was treated and "
               f"{outcome}; a confounder that wasn't measured would bias it.")
    return PropensityResult(
        outcome=outcome, treatment=treatment, estimand=estimand, effect=effect, ci_low=lo, ci_high=hi, p_value=p,
        ipw_effect=ipw, naive_diff=naive, rel_effect=rel, treated_mean=target_mean, control_mean=counterfactual,
        n=n, n_treated=int(t.sum()), n_trimmed=n_trimmed, ess_treated=ess_t, ess_control=ess_c, balance=balance,
        propensity_hist=hist, warnings=warns, interpretation=interp,
    )


# ---------------------------------------------------------------- interrupted time series


class ITSResult(BaseModel):
    value_col: str
    freq: str
    agg: str
    intervention: str
    level_change: float
    level_ci: tuple[float, float]
    level_p: float
    slope_change: float
    slope_ci: tuple[float, float]
    slope_p: float
    cumulative_effect: float
    cumulative_ci: tuple[float, float]
    avg_effect: float
    rel_effect: float | None
    pre_periods: int
    post_periods: int
    seasonal: str | None
    placebo_p: float | None
    series: list[tuple[str, float, float, float | None]]  # date, actual, fitted, counterfactual (post only)
    warnings: list[str] = []
    interpretation: str = ""


_SEASONAL = {"D": ("weekday", lambda ix: ix.day_of_week, 7), "B": ("weekday", lambda ix: ix.day_of_week, 5),
             "MS": ("month", lambda ix: ix.month, 12), "M": ("month", lambda ix: ix.month, 12),
             "ME": ("month", lambda ix: ix.month, 12), "QS": ("quarter", lambda ix: ix.quarter, 4)}


def _its_design(index: pd.DatetimeIndex, t0: int, seasonal):
    n = len(index)
    tt = np.arange(n, dtype=float)
    post = (tt >= t0).astype(float)
    X = pd.DataFrame({"const": 1.0, "time": tt, "level": post, "slope": post * (tt - t0)}, index=index)
    if seasonal is not None:
        name, fn, _ = seasonal
        dummies = pd.get_dummies(pd.Series(fn(index), index=index).astype(str), prefix=name, drop_first=True,
                                 dtype=float)
        X = pd.concat([X, dummies], axis=1)
    return X


def interrupted_time_series(
    df: pd.DataFrame, date_col: str, value_col: str, intervention, agg: Literal["sum", "mean"] | None = None,
    freq: str | None = None,
) -> ITSResult:
    """Level and slope change at ``intervention`` (a date), against the pre-period's trend carried forward."""
    import statsmodels.api as sm

    from adsci.analytics.forecasting import _fmt, _prepare
    from adsci.analytics.measures import is_additive

    agg = agg or ("sum" if is_additive(value_col) else "mean")
    series, freq = _prepare(df, date_col, value_col, freq, agg)
    when = pd.Timestamp(intervention)
    t0 = int(np.searchsorted(series.index.values, when.to_datetime64()))
    pre_n, post_n = t0, len(series) - t0
    if pre_n < 4 or post_n < 2:
        raise ValueError(f"Need at least 4 periods before and 2 after the intervention; there are {pre_n} before "
                         f"and {post_n} after ({freq} periods).")
    warns: list[str] = []
    if pre_n < 8:
        warns.append(f"Only {pre_n} periods before the intervention: the pre-period trend is uncertain.")
    if series.attrs.get("dropped_partial"):
        warns.append(f"The last period ({series.attrs['dropped_partial']}) was incomplete and was left out.")
    base = freq.split("-")[0]
    seasonal = _SEASONAL.get(base)
    if seasonal is not None and pre_n < 2 * seasonal[2]:
        seasonal = None
    y = series.to_numpy(dtype=float)
    X = _its_design(series.index, t0, seasonal)
    lags = max(1, int(round(len(y) ** 0.25)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = sm.OLS(y, X).fit(cov_type="HAC", cov_kwds={"maxlags": lags})
    ci = fit.conf_int()
    fitted = fit.predict(X)
    X_cf = X.copy()
    X_cf[["level", "slope"]] = 0.0
    counter = fit.predict(X_cf)

    # Cumulative effect over the post-period: sum of level + slope*(t - t0), a linear combination of two params.
    k = np.arange(post_n, dtype=float)
    cvec = np.zeros(len(fit.params))
    names = list(X.columns)
    cvec[names.index("level")] = post_n
    cvec[names.index("slope")] = k.sum()
    cum = float(cvec @ fit.params.to_numpy())
    cum_se = float(np.sqrt(cvec @ fit.cov_params().to_numpy() @ cvec))
    avg = cum / post_n
    cf_post = counter[t0:]
    rel = avg / float(np.mean(cf_post)) if np.mean(cf_post) else None

    placebo_p = None
    if pre_n >= 12:
        half = pre_n // 2
        pre_series = series.iloc[:pre_n]
        Xp = _its_design(pre_series.index, half, seasonal if seasonal and pre_n >= 2 * seasonal[2] else None)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            pf = sm.OLS(pre_series.to_numpy(dtype=float), Xp).fit(cov_type="HAC", cov_kwds={"maxlags": lags})
        placebo_p = float(pf.pvalues["level"])
        if placebo_p < 0.05:
            warns.append(f"A placebo intervention halfway through the pre-period also finds a level change "
                         f"({_p_text(placebo_p)}): the series shifts on its own, so the real estimate may not be due "
                         "to the intervention.")
    else:
        warns.append("Too few pre-period points for a placebo check (needs 12).")
    resid = y - fitted
    dw = float(np.sum(np.diff(resid) ** 2) / np.sum(resid**2)) if np.sum(resid**2) else 2.0
    if dw < 1.0:
        warns.append("The residuals are strongly autocorrelated; the Newey-West errors allow for it, but a model "
                     "with a richer time structure may fit better.")

    def pci(name):
        return float(ci.loc[name, 0]), float(ci.loc[name, 1])

    level, slope = float(fit.params["level"]), float(fit.params["slope"])
    lp, sp = float(fit.pvalues["level"]), float(fit.pvalues["slope"])
    rows = []
    for i, ts in enumerate(series.index):
        rows.append((_fmt(ts, freq), float(y[i]), round(float(fitted.iloc[i]), 6),
                     round(float(counter.iloc[i]), 6) if i >= t0 else None))
    sig = "statistically significant" if lp < 0.05 else "not statistically significant"
    interp = (f"At {when.date()}, {value_col} ({agg} per {freq} period) shifted by {_g(level)} in level (95% CI "
              f"{_g(pci('level')[0])} to {_g(pci('level')[1])}, {_p_text(lp)}; {sig}) and by {_g(slope)} per period "
              f"in trend ({_p_text(sp)}). Over the {post_n} periods after, the total difference from the pre-period "
              f"trend carried forward is {_g(cum)} (95% CI {_g(cum - 1.96 * cum_se)} to {_g(cum + 1.96 * cum_se)})")
    interp += f", {rel:+.1%} per period." if rel is not None else "."
    interp += (" This is causal only if nothing else changed at the same time and the pre-period trend would have "
               "continued; a comparison series that the intervention didn't touch would make it stronger.")
    return ITSResult(
        value_col=value_col, freq=freq, agg=agg, intervention=str(when.date()), level_change=level,
        level_ci=pci("level"), level_p=lp, slope_change=slope, slope_ci=pci("slope"), slope_p=sp,
        cumulative_effect=cum, cumulative_ci=(cum - 1.96 * cum_se, cum + 1.96 * cum_se), avg_effect=avg,
        rel_effect=rel, pre_periods=pre_n, post_periods=post_n, seasonal=seasonal[0] if seasonal else None,
        placebo_p=placebo_p, series=rows, warnings=warns, interpretation=interp,
    )

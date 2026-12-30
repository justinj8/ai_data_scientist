"""Survival (time-to-event) analysis: how long until churn, failure or conversion, counting the rows still waiting.

A plain average of "time until churn" over churned customers ignores everyone who has not churned yet and
understates how long customers stay. Survival methods treat those rows as censored: known to last at least as
long as observed.

- Kaplan-Meier curves (overall or per group) with log-log 95% CIs, and the median survival time with its CI.
- Log-rank test across groups.
- Optional Cox proportional-hazards model on covariates: hazard ratios with 95% CIs (a ratio above 1 means the
  event comes sooner), and a check of the proportional-hazards assumption (Schoenfeld-residual correlation with
  time).
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from pydantic import BaseModel
from scipy import stats

MAX_GROUPS = 12
MAX_CURVE_POINTS = 200
MAX_COX_TERMS = 40


class SurvivalCurve(BaseModel):
    group: str
    n: int
    events: int
    times: list[float]
    survival: list[float]
    ci_low: list[float]
    ci_high: list[float]
    median: float | None  # None: survival never drops to 50% within the data
    median_ci: tuple[float | None, float | None]
    survival_at: dict[str, float]  # survival probability at a few reference times


class HazardRatio(BaseModel):
    term: str
    hazard_ratio: float | None
    ci_low: float | None
    ci_high: float | None
    p_value: float
    unstable: bool = False  # separation: the estimate runs off to infinity
    ph_p_value: float | None = None  # proportional-hazards check; small means the ratio changes over time


class SurvivalResult(BaseModel):
    duration_col: str
    event_col: str
    group_col: str | None
    n: int
    events: int
    curves: list[SurvivalCurve]
    logrank_p: float | None = None
    logrank_chi2: float | None = None
    cox: list[HazardRatio] = []
    cox_references: dict[str, str] = {}
    warnings: list[str] = []
    interpretation: str = ""


def _events(s: pd.Series) -> pd.Series:
    if pd.api.types.is_bool_dtype(s):
        return s.astype(int)
    if pd.api.types.is_numeric_dtype(s):
        vals = set(pd.unique(s.dropna()))
        if not vals <= {0, 1}:
            raise ValueError(f"The event column must be 0/1 (1 = the event happened); found values {sorted(vals)[:6]}.")
        return s.astype(int)
    low = s.astype(str).str.strip().str.lower()
    mapped = low.map({"true": 1, "yes": 1, "1": 1, "y": 1, "false": 0, "no": 0, "0": 0, "n": 0})
    if mapped.isna().any():
        raise ValueError("The event column must be 0/1 or true/false (1 = the event happened).")
    return mapped.astype(int)


def _km(t: np.ndarray, e: np.ndarray, group: str, ref_times: list[float]) -> SurvivalCurve:
    from statsmodels.duration.survfunc import SurvfuncRight

    sf = SurvfuncRight(t, e)
    times = np.asarray(sf.surv_times, dtype=float)
    surv = np.asarray(sf.surv_prob, dtype=float)
    lo, hi = _loglog_ci(sf)
    if len(times) > MAX_CURVE_POINTS:
        idx = np.unique(np.linspace(0, len(times) - 1, MAX_CURVE_POINTS).round().astype(int))
        times, surv, lo, hi = times[idx], surv[idx], lo[idx], hi[idx]
    median = med_lo = med_hi = None
    if (sf.surv_prob <= 0.5).any():
        median = float(sf.quantile(0.5))
        try:
            ml, mh = sf.quantile_ci(0.5)
            med_lo = None if ml is None or not np.isfinite(ml) else float(ml)
            med_hi = None if mh is None or not np.isfinite(mh) else float(mh)
        except Exception:  # noqa: BLE001 - the CI is optional
            pass
    at = {}
    for rt in ref_times:
        k = np.searchsorted(sf.surv_times, rt, side="right") - 1
        at[f"{rt:g}"] = float(sf.surv_prob[k]) if k >= 0 else 1.0
    return SurvivalCurve(
        group=group, n=int(len(t)), events=int(e.sum()), times=times.tolist(), survival=surv.tolist(),
        ci_low=lo.tolist(), ci_high=hi.tolist(), median=median, median_ci=(med_lo, med_hi), survival_at=at,
    )


def _loglog_ci(sf) -> tuple[np.ndarray, np.ndarray]:
    """Pointwise 95% CI on the log(-log S) scale (stays inside [0, 1])."""
    s = np.asarray(sf.surv_prob, dtype=float)
    se = np.asarray(sf.surv_prob_se, dtype=float)
    z = stats.norm.ppf(0.975)
    with np.errstate(divide="ignore", invalid="ignore"):
        lls = np.log(-np.log(s))
        se_ll = se / (s * np.abs(np.log(s)))
        lo = np.exp(-np.exp(lls + z * se_ll))
        hi = np.exp(-np.exp(lls - z * se_ll))
    bad = ~np.isfinite(lo) | ~np.isfinite(hi)
    lo[bad], hi[bad] = s[bad], s[bad]
    return np.clip(lo, 0, 1), np.clip(hi, 0, 1)


def _design(data: pd.DataFrame, covariates: list[str]) -> tuple[pd.DataFrame, dict[str, str], list[str]]:
    parts, refs, notes = [], {}, []
    for c in covariates:
        s = data[c]
        if pd.api.types.is_bool_dtype(s):
            parts.append(s.astype(float).rename(c))
        elif pd.api.types.is_numeric_dtype(s):
            if s.nunique() < 2:
                notes.append(f"{c} is constant and was left out of the Cox model.")
                continue
            parts.append(s.astype(float).rename(c))
        else:
            s = s.astype(str)
            levels = s.value_counts()
            if len(levels) < 2:
                notes.append(f"{c} is constant and was left out of the Cox model.")
                continue
            if len(levels) > MAX_GROUPS:
                notes.append(f"{c} has {len(levels)} levels (limit {MAX_GROUPS}) and was left out of the Cox model.")
                continue
            ref = str(levels.index[0])
            refs[c] = ref
            parts.append(pd.get_dummies(s, prefix=c, prefix_sep="=", dtype=float).drop(columns=f"{c}={ref}"))
    X = pd.concat(parts, axis=1) if parts else pd.DataFrame(index=data.index)
    return X, refs, notes


def survival_analysis(
    df: pd.DataFrame,
    duration_col: str,
    event_col: str,
    group_col: str | None = None,
    covariates: list[str] | None = None,
) -> SurvivalResult:
    """``duration_col``: time each row was observed (until the event, or until now if it hasn't happened).
    ``event_col``: 1 if the event happened, 0 if the row is censored (still waiting)."""
    covariates = [c for c in (covariates or []) if c not in (duration_col, event_col)]
    cols = [duration_col, event_col] + ([group_col] if group_col else []) + covariates
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"Column(s) not found: {', '.join(missing)}.")
    base_cols = [duration_col, event_col] + ([group_col] if group_col else [])
    raw = df[list(dict.fromkeys(cols))]
    dur = raw[duration_col]
    if pd.api.types.is_datetime64_any_dtype(dur):
        raise ValueError(f"'{duration_col}' is a date. Give a duration instead, e.g. days between start and end "
                         "(or until today for rows still waiting), computed in SQL.")
    if pd.api.types.is_timedelta64_dtype(dur):
        raw = raw.assign(**{duration_col: dur.dt.total_seconds() / 86400})
    # Curves and the log-rank test use every row complete in duration, event and group; only the Cox model
    # also needs the covariates, so a covariate's missing values don't change the curves.
    data = raw.dropna(subset=base_cols).copy()
    warns: list[str] = []
    if len(data) < len(df):
        warns.append(f"{len(df) - len(data):,} rows missing the duration, event or group were left out.")
    t = pd.to_numeric(data[duration_col], errors="coerce")
    if t.isna().any() or not np.isfinite(t).all():
        raise ValueError(f"'{duration_col}' must be a finite number (a duration such as days or months).")
    if (t < 0).any():
        raise ValueError(f"'{duration_col}' has negative durations; check how it was computed.")
    data[duration_col] = t.astype(float)
    data[event_col] = _events(data[event_col])
    if len(data) < 10:
        raise ValueError("Survival analysis needs at least 10 rows.")
    n_events = int(data[event_col].sum())
    if n_events == 0:
        raise ValueError("No events in the data (every row is censored), so nothing can be estimated.")

    tmax = float(data[duration_col].max())
    ref_times = sorted({float(np.round(q, 6)) for q in np.quantile(data[duration_col], [0.25, 0.5, 0.75])})
    curves: list[SurvivalCurve] = []
    lr_p = lr_chi2 = None
    if group_col:
        g = data[group_col].astype(str)
        levels = g.value_counts()
        if len(levels) > MAX_GROUPS:
            raise ValueError(f"'{group_col}' has {len(levels)} groups (limit {MAX_GROUPS}); pick a coarser column.")
        if len(levels) < 2:
            raise ValueError(f"'{group_col}' has only one group.")
        for lv in levels.index:
            m = (g == lv).to_numpy()
            curves.append(_km(data[duration_col].to_numpy()[m], data[event_col].to_numpy()[m], lv, ref_times))
        from statsmodels.duration.survfunc import survdiff

        lr_chi2, lr_p = (float(v) for v in survdiff(data[duration_col].to_numpy(), data[event_col].to_numpy(),
                                                     g.to_numpy()))
        small = [c.group for c in curves if c.events < 5]
        if small:
            warns.append(f"Fewer than 5 events in group(s) {', '.join(small)}; their curves are unreliable.")
    else:
        curves.append(_km(data[duration_col].to_numpy(), data[event_col].to_numpy(), "all", ref_times))

    cox: list[HazardRatio] = []
    refs: dict[str, str] = {}
    if covariates:
        from statsmodels.duration.hazard_regression import PHReg

        cdata = data.dropna(subset=covariates)
        if len(cdata) < len(data):
            warns.append(f"The Cox model uses the {len(cdata):,} rows with every covariate present.")
        X, refs, notes = _design(cdata, covariates)
        warns += notes
        X, collinear = _drop_collinear(X)
        if collinear:
            warns.append(f"Left out of the Cox model because they duplicate other terms: {', '.join(collinear)}.")
        if X.shape[1] > MAX_COX_TERMS:
            raise ValueError(f"Too many Cox model terms ({X.shape[1]}; limit {MAX_COX_TERMS}).")
        if X.shape[1]:
            ce = int(cdata[event_col].sum())
            if ce < 10 * X.shape[1]:
                warns.append(f"Only {ce / X.shape[1]:.0f} events per Cox term (10+ is a common minimum); "
                             "hazard ratios are unstable.")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    fit = PHReg(cdata[duration_col].to_numpy(), X.to_numpy(), status=cdata[event_col].to_numpy(),
                                ties="efron").fit()
            except np.linalg.LinAlgError as e:
                raise ValueError("The Cox model could not be fit: some covariates are redundant or one level has no "
                                 "variation in events. Drop or pool them.") from e
            params, bse, pvals = np.asarray(fit.params), np.asarray(fit.bse), np.asarray(fit.pvalues)
            ph = _ph_check(fit, cdata[duration_col].to_numpy(), cdata[event_col].to_numpy())
            z = stats.norm.ppf(0.975)
            unstable = []
            for j, term in enumerate(X.columns):
                b, se = float(params[j]), float(bse[j])
                bad = not (np.isfinite(b) and np.isfinite(se)) or abs(b) > 10
                if bad:
                    unstable.append(term)
                ph_p = None if ph is None or not np.isfinite(ph[j]) else ph[j]
                cox.append(HazardRatio(
                    term=term, hazard_ratio=None if bad else float(np.exp(b)),
                    ci_low=None if bad else float(np.exp(b - z * se)), ci_high=None if bad else float(np.exp(b + z * se)),
                    p_value=1.0 if bad or not np.isfinite(pvals[j]) else float(pvals[j]), unstable=bad, ph_p_value=ph_p,
                ))
            if unstable:
                warns.append(f"No usable hazard ratio for {', '.join(unstable)}: one level has (almost) no events or "
                             "all of them, so the estimate runs off to infinity. Pool or drop it.")
            cox.sort(key=lambda h: h.p_value)
            viol = [h.term for h in cox if h.ph_p_value is not None and h.ph_p_value < 0.01]
            if viol:
                warns.append(f"The proportional-hazards assumption looks violated for {', '.join(viol)} (its effect "
                             "changes over time); read those hazard ratios as averages over follow-up.")

    censored = 1 - n_events / len(data)
    parts = [f"{len(data):,} rows, {n_events:,} events ({censored:.0%} still waiting, counted as censored), "
             f"followed for up to {tmax:g} {duration_col}."]
    for c in curves[:6]:
        med = "not reached" if c.median is None else f"{c.median:g}"
        parts.append(f"{'Overall' if c.group == 'all' else f'{group_col}={c.group}'}: median time to event {med}.")
    if lr_p is not None:
        parts.append(f"The curves {'differ' if lr_p < 0.05 else 'do not differ'} significantly "
                     f"(log-rank p = {lr_p:.3g}).")
    sig = [h for h in cox if h.p_value < 0.05 and not h.unstable]
    if sig:
        parts.append("Cox model, holding the other covariates fixed: " + "; ".join(
            f"{h.term} hazard ratio {h.hazard_ratio:.3g} (95% CI {h.ci_low:.3g} to {h.ci_high:.3g})" for h in sig[:5])
            + ". A ratio above 1 means the event tends to come sooner.")
    if refs:
        parts.append("Categories are compared with " + ", ".join(f"{k}={v}" for k, v in refs.items()) + ".")
    parts.append("These are associations, not causal effects.")
    return SurvivalResult(
        duration_col=duration_col, event_col=event_col, group_col=group_col, n=len(data), events=n_events,
        curves=curves, logrank_p=lr_p, logrank_chi2=lr_chi2, cox=cox, cox_references=refs, warnings=warns,
        interpretation=" ".join(parts),
    )


def _drop_collinear(X: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Drop columns that are linear combinations of earlier ones (QR with a rank tolerance)."""
    if X.shape[1] < 2:
        return X, []
    A = X.to_numpy(float)
    A = (A - A.mean(0)) / np.where(A.std(0) > 0, A.std(0), 1)
    keep: list[int] = []
    for j in range(A.shape[1]):
        cols = keep + [j]
        if np.linalg.matrix_rank(A[:, cols], tol=1e-8 * np.sqrt(len(A))) == len(cols):
            keep.append(j)
    dropped = [c for i, c in enumerate(X.columns) if i not in keep]
    return X.iloc[:, keep], dropped


def _ph_check(fit, t: np.ndarray, e: np.ndarray) -> list[float] | None:
    """Correlation of each covariate's Schoenfeld residuals with event time (rank), as in Grambsch-Therneau's
    simpler form. Returns a p-value per covariate."""
    try:
        r = np.asarray(fit.schoenfeld_residuals)
    except Exception:  # noqa: BLE001
        return None
    ok = (e == 1) & np.all(np.isfinite(r), axis=1)
    if ok.sum() < 5:
        return None
    ranks = stats.rankdata(t[ok])
    return [float(stats.pearsonr(ranks, r[ok, j]).pvalue) if np.ptp(r[ok, j]) > 0 else 1.0 for j in range(r.shape[1])]

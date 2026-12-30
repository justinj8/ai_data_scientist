"""Regression with controls: how an outcome moves with each predictor while holding the others fixed.

- Numeric outcome: ordinary least squares with heteroskedasticity-robust (HC3) standard errors, so the CIs hold
  when the spread of the residuals varies.
- 0/1 outcome: logistic regression; coefficients are also given as odds ratios, with robust sandwich (HC0)
  standard errors. A term the outcome nearly separates (its estimate runs off towards infinity) is flagged and not
  reported as significant, since its robust error collapses rather than growing.
- Categorical predictors are one-hot encoded against their most common level (the reference), which is named;
  numeric 0/1 predictors use 0. Levels with fewer than 10 rows are pooled into "(other)".
- Checks: multicollinearity (variance inflation factor), rows per coefficient, and, for OLS, Breusch-Pagan for
  unequal residual spread (informational, since the robust errors already allow for it).

The coefficients are conditional associations. They estimate causal effects only under strong assumptions (no
unmeasured confounders, the right functional form), which the result says.
"""

from __future__ import annotations

import warnings
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel

MAX_LEVELS = 20
MIN_LEVEL_ROWS = 10
SEPARATION_COEF = 10.0
MAX_TERMS = 60
VIF_WARN = 10.0


class Coefficient(BaseModel):
    term: str
    coef: float
    ci_low: float | None  # None when the estimate is unstable (near-separation)
    ci_high: float | None
    p_value: float
    odds_ratio: float | None = None
    or_ci: tuple[float, float] | None = None
    std_coef: float | None = None  # OLS, numeric predictors: SDs of outcome per SD of predictor
    vif: float | None = None
    unstable: bool = False  # near-separation: the estimate is not trustworthy


class RegressionResult(BaseModel):
    kind: Literal["ols", "logit"]
    target: str
    n: int
    n_terms: int
    r2: float | None = None
    adj_r2: float | None = None
    pseudo_r2: float | None = None
    f_or_lr_p: float
    coefficients: list[Coefficient]
    references: dict[str, str]
    dropped: list[tuple[str, str]] = []
    warnings: list[str] = []
    interpretation: str = ""


def _is_binary(y: pd.Series) -> bool:
    return pd.api.types.is_bool_dtype(y) or set(pd.unique(y.dropna())) <= {0, 1}


def _vif(X: pd.DataFrame) -> dict[str, float]:
    """VIF_j = 1 / (1 - R^2_j), regressing each column on the others (constant included)."""
    out: dict[str, float] = {}
    cols = [c for c in X.columns if c != "const"]
    A = X.to_numpy(dtype=float)
    for c in cols:
        j = X.columns.get_loc(c)
        y = A[:, j]
        others = np.delete(A, j, axis=1)
        beta, *_ = np.linalg.lstsq(others, y, rcond=None)
        resid = y - others @ beta
        ss_tot = ((y - y.mean()) ** 2).sum()
        r2 = 1 - (resid**2).sum() / ss_tot if ss_tot > 0 else 1.0
        out[c] = float(np.inf) if r2 >= 1 else float(1 / (1 - r2))
    return out


def regression_analysis(
    df: pd.DataFrame,
    target: str,
    predictors: list[str],
    kind: Literal["ols", "logit"] | None = None,
    alpha: float = 0.05,
) -> RegressionResult:
    import statsmodels.api as sm
    from statsmodels.stats.diagnostic import het_breuschpagan

    if target not in df.columns:
        raise ValueError(f"Target column '{target}' not found.")
    predictors = [p for p in dict.fromkeys(predictors) if p != target]
    if not predictors:
        raise ValueError("Give at least one predictor.")
    missing = [p for p in predictors if p not in df.columns]
    if missing:
        raise ValueError(f"Column(s) not found: {', '.join(missing)}.")

    data = df[[target, *predictors]].dropna()
    warns: list[str] = []
    if len(data) < len(df):
        warns.append(f"{len(df) - len(data):,} rows with missing values were left out ({len(data):,} used).")
    y_raw = data[target]
    if kind is None:
        kind = "logit" if _is_binary(y_raw) else "ols"
    if kind == "logit":
        if not _is_binary(y_raw):
            raise ValueError(f"Logistic regression needs a 0/1 outcome; '{target}' has other values.")
        y = y_raw.astype(float)
    else:
        y = pd.to_numeric(y_raw, errors="coerce")
        if y.isna().any():
            raise ValueError(f"'{target}' must be numeric for linear regression.")

    parts, refs, dropped, numeric_cols = [], {}, [], []
    for p in predictors:
        s = data[p]
        if pd.api.types.is_object_dtype(s) or pd.api.types.is_string_dtype(s):
            num = pd.to_numeric(s, errors="coerce")
            if num.notna().all():
                s = num  # numbers stored as text
        if s.nunique() < 2:
            dropped.append((p, "constant"))
            continue
        if pd.api.types.is_bool_dtype(s):
            parts.append(s.astype(float).rename(p))
            numeric_cols.append(p)
        elif pd.api.types.is_numeric_dtype(s) and s.nunique() > 2:
            parts.append(s.astype(float).rename(p))
            numeric_cols.append(p)
        elif pd.api.types.is_datetime64_any_dtype(s):
            dropped.append((p, "datetime; derive a numeric feature (e.g. days since start) first"))
        elif pd.api.types.is_numeric_dtype(s) and set(s.unique()) <= {0, 1}:
            parts.append(s.astype(float).rename(p))  # a 0/1 flag: coefficient is "1 vs 0"
            numeric_cols.append(p)
        else:
            s = s.astype(str)
            levels = s.value_counts()
            rare = levels[levels < MIN_LEVEL_ROWS].index
            if len(rare) and len(levels) - len(rare) >= 1:
                s = s.where(~s.isin(rare), "(other)")
                levels = s.value_counts()
                warns.append(f"{p}: {len(rare)} level(s) with fewer than {MIN_LEVEL_ROWS} rows pooled into '(other)'.")
            if len(levels) < 2:
                dropped.append((p, "constant after pooling rare levels"))
                continue
            if len(levels) > MAX_LEVELS:
                dropped.append((p, f"{len(levels)} categories (limit {MAX_LEVELS}); group rare levels first"))
                continue
            ref = str(levels.index[0])
            refs[p] = ref
            dummies = pd.get_dummies(s, prefix=p, prefix_sep="=", dtype=float).drop(columns=f"{p}={ref}")
            parts.append(dummies)
    if not parts:
        raise ValueError("No usable predictors: " + "; ".join(f"{c} ({why})" for c, why in dropped))
    X = pd.concat(parts, axis=1)
    X = X.loc[:, X.std() > 0]
    if X.shape[1] == 0:
        raise ValueError("No usable predictors: every predictor is constant among the rows used.")
    if X.shape[1] > MAX_TERMS:
        raise ValueError(f"Too many terms ({X.shape[1]}; the limit is {MAX_TERMS}). Use fewer or coarser predictors.")
    X = sm.add_constant(X, has_constant="add")
    n, k = X.shape
    if n <= k + 1:
        raise ValueError(f"Too few rows ({n}) for {k} coefficients.")
    if n < 10 * (k - 1):
        warns.append(f"Only {n / (k - 1):.0f} rows per coefficient (10+ is a common minimum); estimates are unstable.")

    vifs = _vif(X) if k > 2 else {}
    high = [f"{c} ({v:.0f})" if np.isfinite(v) else f"{c} (perfect)" for c, v in vifs.items() if v > VIF_WARN]
    if high:
        warns.append(f"Strong multicollinearity (VIF > {VIF_WARN:.0f}): {', '.join(high)}. Their separate "
                     "coefficients are unreliable; drop or combine overlapping predictors.")

    if kind == "ols":
        fit = sm.OLS(y, X).fit(cov_type="HC3")
        r2, adj, pseudo = float(fit.rsquared), float(fit.rsquared_adj), None
        overall_p = float(fit.f_pvalue)
        try:
            bp_p = float(het_breuschpagan(fit.resid, X)[1])
            if bp_p < 0.05:
                warns.append(f"Residual spread varies with the predictors (Breusch-Pagan p = {bp_p:.3g}); "
                             "robust (HC3) errors already account for it.")
        except Exception:  # noqa: BLE001 - a diagnostic only
            pass
    else:
        if y.nunique() < 2:
            raise ValueError(f"'{target}' has only one value among the rows used.")
        try:
            with warnings.catch_warnings():  # separation and convergence are reported in the result instead
                warnings.simplefilter("ignore")
                fit = sm.Logit(y, X).fit(disp=0, maxiter=200, cov_type="HC0")
                naive = sm.Logit(y, X).fit(disp=0, maxiter=200, start_params=fit.params.to_numpy())
        except np.linalg.LinAlgError as e:
            raise ValueError("The logistic model could not be fit (a predictor may separate the outcome perfectly "
                             "or duplicate another).") from e
        unstable_terms = {
            t for t in X.columns if t != "const" and (
                abs(float(fit.params[t])) > SEPARATION_COEF
                or float(naive.bse[t]) > 10 * float(fit.bse[t])
                or not np.isfinite(float(naive.bse[t])))
        }
        if not fit.mle_retvals.get("converged", True) or unstable_terms:
            warns.append("The outcome is (nearly) perfectly separated by "
                         + (", ".join(sorted(unstable_terms)) or "a predictor")
                         + "; those estimates are unreliable and are not reported as significant. Pool or drop them.")
        r2 = adj = None
        pseudo = float(fit.prsquared)
        overall_p = float(fit.llr_pvalue)

    unstable_terms = unstable_terms if kind == "logit" else set()
    ci = fit.conf_int(alpha)
    sd_y = float(y.std()) if kind == "ols" else None
    coefs = []
    for term in X.columns:
        if term == "const":
            continue
        c, lo, hi, p = float(fit.params[term]), float(ci.loc[term, 0]), float(ci.loc[term, 1]), float(fit.pvalues[term])
        bad = term in unstable_terms
        co = Coefficient(term=term, coef=c, ci_low=None if bad else lo, ci_high=None if bad else hi,
                         p_value=1.0 if bad else p, vif=vifs.get(term), unstable=bad)
        if kind == "logit":
            co.odds_ratio = float(np.exp(np.clip(c, -700, 700)))
            co.or_ci = None if bad else (float(np.exp(lo)), float(np.exp(hi)))
        elif term in numeric_cols and sd_y:
            co.std_coef = c * float(X[term].std()) / sd_y
        coefs.append(co)
    coefs.sort(key=lambda c: c.p_value)

    sig = [c for c in coefs if c.p_value < alpha and not c.unstable]

    def unit(term: str) -> str:
        base = term.split("=", 1)[0]
        if base in refs and "=" in term and term not in numeric_cols:
            return f"vs {base}={refs[base]}"
        return "1 vs 0" if term in numeric_cols and set(X[term].unique()) <= {0.0, 1.0} else "per unit"

    def p_txt(p: float) -> str:
        return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"

    if kind == "ols":
        head = f"Linear regression of {target} on {len(predictors)} predictor(s), n = {n:,}: R² = {r2:.3f}."
        detail = "; ".join(
            f"{c.term}: {c.coef:+.4g} {unit(c.term)} (95% CI {c.ci_low:.4g} to {c.ci_high:.4g}, {p_txt(c.p_value)})"
            for c in sig[:5]
        )
    else:
        head = f"Logistic regression of {target} on {len(predictors)} predictor(s), n = {n:,}: pseudo R² = {pseudo:.3f}."
        detail = "; ".join(
            f"{c.term}: odds x{c.odds_ratio:.4g} {unit(c.term)} (95% CI {c.or_ci[0]:.4g} to {c.or_ci[1]:.4g}, "
            f"{p_txt(c.p_value)})"
            for c in sig[:5]
        )
    ref_txt = ("Categories are compared with " + ", ".join(f"{k}={v}" for k, v in refs.items()) + ". ") if refs else ""
    interp = (
        f"{head} "
        + (f"Holding the other predictors fixed, significant at {alpha:g}: {detail}. " if sig
           else "No predictor is significant once the others are held fixed. ")
        + ref_txt
        + "These are associations adjusted for the included predictors; they are causal only if no important "
        "confounder is missing."
    )
    return RegressionResult(
        kind=kind, target=target, n=n, n_terms=k - 1, r2=r2, adj_r2=adj, pseudo_r2=pseudo, f_or_lr_p=overall_p,
        coefficients=coefs, references=refs, dropped=dropped, warnings=warns, interpretation=interp,
    )


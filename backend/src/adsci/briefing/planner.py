"""Deterministic briefing planner: find the most important facts in a workspace's tables.

Each detector reads one table and returns zero or more template-worded ``Finding``s. Every number written
in a title or text is also stored in the finding's ``metrics``/``evidence`` in the unit it is shown in
(hence the ``*_pct`` and ``*_pts`` metrics), so ``adsci.agent.verifier.ground`` passes on the wording.
Detectors never raise out of ``plan_findings``: a failure is logged at INFO and the detector is skipped.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from adsci.analytics.anomalies import detect_anomalies
from adsci.analytics.experiments import ab_test
from adsci.analytics.measures import ID_NAME, is_additive, name_tokens
from adsci.analytics.modeling import train_and_evaluate
from adsci.analytics.profile import _as_numeric, profile_frame, semantic_type
from adsci.analytics.stats import association_test, compare_groups
from adsci.briefing.models import Finding, TableFrame
from adsci.kernel.plotly_json import figure_to_plain

log = logging.getLogger(__name__)

GROUP_SAMPLE = 50_000
DRIVER_SAMPLE = 20_000
# The briefing runs unasked on every data change, so its driver model gets a lighter evaluation than the train_model
# tool (5 folds, 10 repeats): enough to rank the models and the features, at about half the cost.
DRIVER_CV_FOLDS = 3
DRIVER_PERM_REPEATS = 5
MAX_GROUP_FINDINGS = 2
# A grouping that explains this much of the measure's variance is near-definitional (plan sets spend), not news.
MAX_GROUP_VARIANCE_EXPLAINED = 0.5
ALPHA = 0.05
MIN_LEVELS, MAX_LEVELS = 2, 12

# Measure names in priority order: an earlier pattern wins over a later one ("revenue" beats "unit_price").
_MEASURE_PATTERNS = ["revenue", "amount", "sales", "total", "price", "value", "spend"]
_MONEY = re.compile(r"revenue|amount|sales|price|spend|cost|income|profit|gmv|total|value", re.IGNORECASE)
# Name tokens of a date that describes an entity (when a customer signed up) rather than an event in time.
_ENTITY_DATE = {"signup", "birth", "birthday", "dob", "created", "registered", "joined"}
_ID_NAME = ID_NAME
_TARGET = re.compile(r"churn|convert|cancel|default|fraud|attrition|subscribed", re.IGNORECASE)
# Name tokens that mark an experiment's assignment column. Only the explicit ones are enough on their own; the
# weak ones (age_bucket, price_bucket, customer_group, ...) also need levels that look like an experiment's
# (A/B, control/treatment, ...), and a third or fourth single letter (A/B/C tiers) never counts for them.
_STRONG_VARIANT_TOKENS = {"variant", "experiment", "treatment"}
_WEAK_VARIANT_TOKENS = {"variation", "arm", "bucket", "ab", "group"}
_EXPERIMENT_LEVEL = re.compile(
    r"^(?:[a-d]|control|ctrl|treatment|treated|test|baseline|holdout|variant|"
    r"(?:variant|group|arm|treatment|test|v)[ _-]?(?:[a-d]|\d+))$", re.IGNORECASE)
_TIER_LETTER = re.compile(r"^[c-z]$", re.IGNORECASE)
_ISO_DATE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}([ T]\d{1,2}:\d{2}(:\d{2})?)?")
_OTHER_DATE = re.compile(r"^\d{1,2}/\d{1,2}/\d{2,4}$")
_WARNING_RANK = {"high_missing": 0, "duplicates": 1, "constant": 2, "possible_leakage": 3, "outliers": 4,
                 "high_skew": 5}
# No left margin: the frontend sizes it to fit the axis labels (automargin).
_CHART_LAYOUT = {"margin": {"r": 10, "t": 30, "b": 30}, "height": 260, "showlegend": False}


# ---------------------------------------------------------------------------------------------- formatting


_tokens = name_tokens
_is_additive = is_additive


def _human(col: str) -> str:
    return re.sub(r"[_\s]+", " ", str(col)).strip()


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _amount(x: float, money: bool) -> str:
    """Compact amount: $4.66M, $45.2K, $193.20 (or 4.66M, 45.2K, 193 without the currency)."""
    cur = "$" if money else ""
    a = abs(x)
    sign = "-" if x < 0 else ""
    if a >= 1e6:
        body = f"{a / 1e6:.2f}M"
    elif a >= 1e4:
        body = f"{a / 1e3:.1f}K"
    elif money:
        body = f"{a:,.2f}"
    elif a >= 100 or float(a).is_integer():
        body = f"{a:,.0f}"
    else:
        body = f"{a:.2f}"
    return f"{sign}{cur}{body}"


def _join_names(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _name(t: TableFrame) -> str:
    """How findings name a table: its label (a combined dataset's name) when it has one, else the table."""
    return t.label or t.table


def _rows_noun(table: str) -> str:
    """Plural noun for the table's rows: "orders" -> "orders", "t" -> "t rows"."""
    name = _human(table)
    return name if name.lower().endswith("s") else f"{name} rows"


def _row_noun(table: str) -> str:
    name = _human(table)
    return name[:-1] if name.lower().endswith("s") and len(name) > 1 else "row"


def _chart(fig) -> dict:
    fig.update_layout(**_CHART_LAYOUT)
    return figure_to_plain(fig)


def _finding(kind: str, t: TableFrame, subject: str, **kw) -> Finding:
    return Finding(id=f"{kind}:{t.table}:{subject}", kind=kind, source=t.source, table=t.table, **kw)


# ---------------------------------------------------------------------------------------------- column roles


def _coerce_dates(df: pd.DataFrame) -> pd.DataFrame:
    """Parse text columns that hold dates (CSV readers leave them as strings)."""
    out = df.copy()
    for c in out.columns:
        s = out[c]
        if pd.api.types.is_numeric_dtype(s) or pd.api.types.is_bool_dtype(s) or pd.api.types.is_datetime64_any_dtype(s):
            continue
        vals = s.dropna()
        if vals.empty:
            continue
        head = vals.astype(str).str.strip().head(200)
        if head.str.match(_ISO_DATE).mean() >= 0.95:
            parsed = pd.to_datetime(s, errors="coerce", format="ISO8601")
        elif head.str.match(_OTHER_DATE).mean() >= 0.95:
            parsed = pd.to_datetime(s, errors="coerce")
        else:
            continue
        if parsed.notna().sum() >= 0.95 * len(vals):
            out[c] = parsed
    return out


@dataclass
class Roles:
    semantic: dict[str, str]
    ids: list[str]
    measure: str | None
    date: str | None
    categoricals: list[str]
    binaries: list[str]


def _is_id_like(s: pd.Series, sem: str) -> bool:
    if sem == "id" or _ID_NAME.search(str(s.name)):
        return True
    n = int(s.notna().sum())
    integerish = pd.api.types.is_integer_dtype(s) or sem == "text"
    return bool(n and integerish and s.nunique(dropna=True) / n > 0.95)


def _roles(df: pd.DataFrame) -> Roles:
    sem = {c: semantic_type(df[c]) for c in df.columns}
    ids = [c for c in df.columns if _is_id_like(df[c], sem[c])]
    numeric = [c for c in df.columns if sem[c] == "numeric" and c not in ids]
    measure = None
    for pat in _MEASURE_PATTERNS:
        measure = next((c for c in numeric if pat in str(c).lower()), None)
        if measure:
            break
    measure = measure or (numeric[0] if numeric else None)
    date = next((c for c in df.columns if sem[c] == "datetime" and df[c].notna().any()), None)
    cats = [c for c in df.columns if sem[c] in ("categorical", "boolean") and c not in ids
            and MIN_LEVELS <= df[c].nunique(dropna=True) <= MAX_LEVELS]
    binaries = [c for c in df.columns if sem[c] == "boolean" and c not in ids]
    return Roles(sem, ids, measure, date, cats, binaries)


def _daily(df: pd.DataFrame, date: str, measure: str) -> pd.Series:
    d = df[[date, measure]].dropna()
    return d.groupby(d[date].dt.normalize())[measure].sum().sort_index()


def _time_ok(r: Roles) -> bool:
    """Sum-over-time detectors need an event date and an additive measure."""
    return bool(r.date and r.measure and _is_additive(r.measure) and not set(_tokens(r.date)) & _ENTITY_DATE)


def _full_years(daily: pd.Series) -> list[int]:
    lo, hi = daily.index.min(), daily.index.max()
    return [y for y in range(lo.year, hi.year + 1)
            if lo <= pd.Timestamp(y, 1, 1) and hi >= pd.Timestamp(y, 12, 31)]


def _full_months(daily: pd.Series) -> list[pd.Period]:
    lo, hi = daily.index.min(), daily.index.max()
    months = pd.period_range(lo, hi, freq="M")
    return [m for m in months if lo <= m.start_time and hi.normalize() >= m.end_time.normalize()]


# ---------------------------------------------------------------------------------------------- detectors


def _trend(t: TableFrame, df: pd.DataFrame, r: Roles) -> list[Finding]:
    if not _time_ok(r):
        return []
    daily = _daily(df, r.date, r.measure)
    if daily.empty:
        return []
    years = _full_years(daily)
    if len(years) >= 2:
        totals = daily.groupby(daily.index.year).sum()
        labels = [str(y) for y in years]
        values = [float(totals.get(y, 0.0)) for y in years]
        period_type = "year"
    else:
        months = _full_months(daily)
        if len(months) < 2:
            return []
        totals = daily.groupby(daily.index.to_period("M")).sum()
        labels = [m.strftime("%B %Y") for m in months]
        values = [float(totals.get(m, 0.0)) for m in months]
        period_type = "month"
    cur, prev = values[-1], values[-2]
    if prev <= 0:
        return []
    growth = cur / prev - 1
    growth_pct = growth * 100
    money = bool(_MONEY.search(str(r.measure)))
    m_h = _human(r.measure)
    verb = "grew" if growth >= 0 else "fell"
    if money:
        text = f"{labels[-1]} brought in {_amount(cur, True)} against {_amount(prev, True)} in {labels[-2]}."
    else:
        text = f"{labels[-1]} totaled {_amount(cur, False)} {m_h} against {_amount(prev, False)} in {labels[-2]}."
    fig = px.bar(x=labels, y=values, labels={"x": period_type, "y": m_h}, title=f"{_cap(m_h)} by {period_type}")
    return [_finding(
        "trend", t, r.measure, label="Trend", value=f"{growth_pct:+.1f}%",
        title=f"{_cap(m_h)} {verb} {abs(growth_pct):.1f}% in {labels[-1]}.", text=text,
        metrics={"growth": growth, "growth_pct": growth_pct, "current": cur, "previous": prev,
                 "period": labels[-1], "previous_period": labels[-2], "period_type": period_type},
        evidence={"periods": labels, "totals": values},
        chart=_chart(fig), importance=0.6 + min(abs(growth), 0.4), method=f"{period_type}-over-{period_type} totals",
    )]


def _seasonality(t: TableFrame, df: pd.DataFrame, r: Roles) -> list[Finding]:
    if not _time_ok(r):
        return []
    daily = _daily(df, r.date, r.measure)
    years = _full_years(daily) if not daily.empty else []
    if not years:
        return []
    year = years[-1]
    in_year = daily[daily.index.year == year]
    total = float(in_year.sum())
    if total <= 0:
        return []
    by_q = in_year.groupby(in_year.index.quarter).sum() / total
    shares = {f"Q{q}": float(by_q.get(q, 0.0)) for q in range(1, 5)}
    peak_q = max(shares, key=shares.get)
    peak = shares[peak_q]
    peak_pct = peak * 100

    weekend = daily[daily.index.day_of_week >= 5]
    weekday = daily[daily.index.day_of_week < 5]
    ratio = float(weekend.mean() / weekday.mean()) if len(weekend) and len(weekday) and weekday.mean() > 0 else 1.0
    weekend_diff_pct = (ratio - 1) * 100
    weekend_clause = abs(ratio - 1) >= 0.10
    strong_peak = peak >= 0.28
    if not (strong_peak or weekend_clause):
        return []
    m_h = _human(r.measure)
    weekend_sentence = f"Weekends run about {abs(weekend_diff_pct):.0f}% {'higher' if ratio > 1 else 'lower'}."
    if strong_peak:
        title = f"{peak_q} is the busiest quarter."
        text = f"{peak_pct:.0f}% of {year} {m_h} came in {peak_q}." + (f" {weekend_sentence}" if weekend_clause else "")
    else:
        title = weekend_sentence
        text = f"Each quarter of {year} brought in a similar share of {m_h}."
    fig = px.bar(x=list(shares), y=[v * 100 for v in shares.values()], labels={"x": "quarter", "y": "% of year"},
                 title=f"Share of {year} {m_h} by quarter")
    return [_finding(
        "seasonality", t, r.measure, label="Seasonality", value=f"{peak_pct:.0f}%", title=title, text=text,
        metrics={"peak_quarter": peak_q, "peak_share": peak, "peak_share_pct": peak_pct, "year": str(year),
                 "weekend_ratio": ratio, "weekend_diff_pct": weekend_diff_pct},
        evidence={"quarter_shares": shares},
        chart=_chart(fig),
        importance=0.35 + max(peak - 0.25, 0.0) * 2 + (0.1 if weekend_clause else 0.0),
        method="quarterly share of the last full year; weekend vs weekday daily mean",
    )]


def _anomalies(t: TableFrame, df: pd.DataFrame, r: Roles) -> list[Finding]:
    if not _time_ok(r):
        return []
    daily = _daily(df, r.date, r.measure)
    frame = daily.rename_axis("date").reset_index(name="value")
    rep = detect_anomalies(frame, date_col="date", value_col="value")
    if not rep.anomalies:
        return []
    n = len(rep.anomalies)
    spikes = [a for a in rep.anomalies if a.score > 0]
    top = max(spikes, key=lambda a: a.score) if spikes else min(rep.anomalies, key=lambda a: a.score)
    money = bool(_MONEY.search(str(r.measure)))
    lead = "The largest spike" if top.score > 0 else "The sharpest drop"
    verb = "brought in" if money else "reached"
    text = (f"{lead}, on {top.index_or_date}, {verb} {_amount(top.value, money)} against about "
            f"{_amount(top.expected, money)} expected.")
    title = "1 day stands out from the usual pattern." if n == 1 else f"{n} days stand out from the usual pattern."
    fig = go.Figure([
        go.Scatter(x=[d.strftime("%Y-%m-%d") for d in daily.index], y=daily.to_numpy(), mode="lines",
                   name=_human(r.measure)),
        go.Scatter(x=[a.index_or_date for a in rep.anomalies], y=[a.value for a in rep.anomalies], mode="markers",
                   name="unusual"),
    ])
    fig.update_layout(title=f"Daily {_human(r.measure)}")
    return [_finding(
        "anomalies", t, r.measure, label="Unusual days", value=str(n), title=title, text=text,
        metrics={"count": n, "spike_date": top.index_or_date, "spike_value": float(top.value),
                 "spike_expected": float(top.expected)},
        evidence={"dates": [a.index_or_date for a in rep.anomalies], "values": [a.value for a in rep.anomalies],
                  "expected": [a.expected for a in rep.anomalies]},
        chart=_chart(fig), importance=0.45 + min(n, 10) * 0.01, method="STL residual robust z-score on daily totals",
    )]


def _variance_explained(name: str | None, eff: float | None) -> float:
    """Put effect sizes on one scale (share of variance explained) so columns can be ranked."""
    if eff is None or not math.isfinite(eff):
        return 0.0
    if name == "Cohen's d":
        return eff**2 / (eff**2 + 4)
    if name in ("rank-biserial correlation", "correlation"):
        return eff**2
    return abs(eff)


def _group_differences(t: TableFrame, df: pd.DataFrame, r: Roles, skip: set[str]) -> list[Finding]:
    if not r.measure:
        return []
    sample = df.sample(GROUP_SAMPLE, random_state=0) if len(df) > GROUP_SAMPLE else df
    row = "row" if t.label else _row_noun(t.table)  # a dataset name is not one thing to count per
    m_h = _human(r.measure)
    money = bool(_MONEY.search(str(r.measure)))
    candidates = []
    for col in r.categoricals:
        if col in skip or col == r.measure:
            continue
        try:
            res = compare_groups(sample, r.measure, col)
        except Exception as e:  # noqa: BLE001 - one column failing must not stop the others
            log.info("briefing: compare_groups(%s, %s) on %s skipped: %s", r.measure, col, t.table, e)
            continue
        if not res.p_value < ALPHA:
            continue
        data = df[[r.measure, col]].dropna()
        means = data.groupby(data[col].astype(str))[r.measure].mean()
        if len(means) < 2:
            continue
        top = str(means.idxmax())
        is_top = data[col].astype(str) == top
        top_mean, rest_mean = float(data.loc[is_top, r.measure].mean()), float(data.loc[~is_top, r.measure].mean())
        if rest_mean <= 0:
            continue
        ratio = top_mean / rest_mean
        explained = _variance_explained(res.effect_size_name, res.effect_size)
        if explained >= MAX_GROUP_VARIANCE_EXPLAINED:
            continue
        candidates.append((explained, col, res, means, top, top_mean, rest_mean, ratio))
    candidates.sort(key=lambda c: -c[0])
    out = []
    for explained, col, res, means, top, top_mean, rest_mean, ratio in candidates[:MAX_GROUP_FINDINGS]:
        ratio_pct = (ratio - 1) * 100
        shown = f"{abs(ratio_pct):.0f}" if abs(ratio_pct) >= 2 else f"{abs(ratio_pct):.1f}"
        more = "more" if ratio >= 1 else "less"
        col_h = _human(col)
        if r.semantic.get(col) == "boolean":
            truthy = _as_numeric(pd.Series([top])).iloc[0] == 1.0
            who = f"{_cap(row)}s {'with' if truthy else 'without'} {col_h}"
            title = f"{who} average {shown}% {more} {m_h}."
            lead = who
        else:
            title = f"The {top} {col_h} averages {shown}% {more} {m_h} per {row}."
            lead = f"{_cap(row)}s in the {top} {col_h}"
        text = f"{lead} average {_amount(top_mean, money)} of {m_h}, against {_amount(rest_mean, money)} for the rest."
        fig = px.bar(x=[str(k) for k in means.index], y=means.to_numpy(), labels={"x": col_h, "y": f"mean {m_h}"},
                     title=f"Mean {m_h} by {col_h}")
        out.append(_finding(
            "group_difference", t, col, label=f"By {col}", value=f"{'+' if ratio >= 1 else '-'}{shown}%",
            title=title, text=text,
            metrics={"group_col": col, "top_level": top, "ratio": ratio, "ratio_pct": ratio_pct,
                     "top_mean": top_mean, "rest_mean": rest_mean, "p_value": res.p_value,
                     "effect_size": float(res.effect_size or 0.0), "variance_explained": explained},
            evidence={"means": {str(k): float(v) for k, v in means.items()}, "test": res.test},
            chart=_chart(fig), importance=0.3 + min(abs(math.log(ratio)), 1.0) * 0.3,
            method=res.test,
        ))
    return out


def _positive_mask(s: pd.Series) -> pd.Series:
    num = _as_numeric(s)
    if num.notna().sum() == s.notna().sum():
        return num == 1.0
    minority = s.value_counts().idxmin()
    return s == minority


def _target_verb(target: str) -> str:
    name = _human(re.sub(r"^(is|has|was)_", "", str(target)))
    return name if name.endswith("ed") else f"are flagged {name}"


def _drivers(t: TableFrame, df: pd.DataFrame, r: Roles, skip: set[str]) -> list[Finding]:
    target = next((c for c in r.binaries if _TARGET.search(str(c)) and c not in skip), None)
    if target is None:
        return []
    data = df.dropna(subset=[target])
    if len(data) > DRIVER_SAMPLE:
        data = data.sample(DRIVER_SAMPLE, random_state=0)
    features = [c for c in data.columns if c != target and c not in r.ids]
    rep = train_and_evaluate(data, target, features=features, cv_folds=DRIVER_CV_FOLDS,
                             perm_repeats=DRIVER_PERM_REPEATS, date_features=False, effects=False)
    best = next(m for m in rep.models if m.name == rep.best_model)
    auc, base_auc = float(best.test.get("roc_auc", 0.5)), float(rep.baseline.get("roc_auc", 0.5))
    if auc < base_auc + 0.02:
        return []
    drivers = [i.feature for i in rep.importances if i.importance > 0][:5]
    if not drivers:
        return []
    pos = _positive_mask(df[target].dropna())
    rate = float(pos.mean())
    rate_pct = rate * 100
    weak, weak_p = None, None
    for col in r.categoricals:
        if col in (target, *r.ids):
            continue
        try:
            p = association_test(data, col, target).p_value
        except Exception as e:  # noqa: BLE001
            log.info("briefing: association_test(%s, %s) skipped: %s", col, target, e)
            continue
        if p >= ALPHA and (weak_p is None or p > weak_p):
            weak, weak_p = col, p
    text = f"{_cap(_human(drivers[0]))} matters most"
    text += f", followed by {_human(drivers[1])}." if len(drivers) > 1 else "."
    if weak:
        text += f" {_cap(_human(weak))} makes little difference."
    label = _TARGET.search(str(target)).group(0).title()
    imps = [i for i in rep.importances if i.feature in drivers]
    fig = px.bar(x=[i.importance for i in imps][::-1], y=[_human(i.feature) for i in imps][::-1], orientation="h",
                 labels={"x": "importance", "y": ""}, title=f"What predicts {_human(target)}")
    metrics = {"rate": rate, "rate_pct": rate_pct, "top_drivers": drivers, "auc": auc, "baseline_auc": base_auc,
               "target": str(target)}
    if weak:
        metrics.update(weak_factor=weak, weak_p_value=float(weak_p))
    return [_finding(
        "drivers", t, target, label=label, value=f"{rate_pct:.1f}%",
        title=f"{rate_pct:.1f}% of {_rows_noun(_name(t))} {_target_verb(target)}.", text=text,
        metrics=metrics, evidence={"importances": [i.model_dump() for i in rep.importances]},
        chart=_chart(fig), importance=0.45 + (auc - 0.5) * 0.6,
        method=f"{rep.best_model} model ({DRIVER_CV_FOLDS}-fold CV, held-out test AUC) with permutation importance",
    )]


def _is_variant_col(s: pd.Series) -> bool:
    if not 2 <= s.nunique(dropna=True) <= 4:
        return False
    tokens = set(_tokens(s.name))
    if tokens & _STRONG_VARIANT_TOKENS:
        return True
    if tokens & _WEAK_VARIANT_TOKENS:
        levels = [str(v).strip() for v in s.dropna().unique()]
        return all(_EXPERIMENT_LEVEL.match(v) and not _TIER_LETTER.match(v) for v in levels)
    return False


def _ab_setup(df: pd.DataFrame, r: Roles) -> tuple[str, str] | None:
    """(variant column, binary outcome) when the table confidently looks like an experiment, else None."""
    variant = next((c for c in df.columns if c not in r.ids and _is_variant_col(df[c])), None)
    if variant is None:
        return None
    metric = next((c for c in r.binaries if c != variant and _TARGET.search(str(c))), None)
    return (variant, metric) if metric else None


def _metric_noun(col: str) -> str:
    low = str(col).lower()
    for pat, noun in (("convert", "conversion"), ("churn", "churn"), ("subscrib", "subscription"),
                      ("cancel", "cancellation")):
        if pat in low:
            return noun
    return _human(col)


def _ab(t: TableFrame, df: pd.DataFrame, r: Roles, setup: tuple[str, str] | None) -> list[Finding]:
    if setup is None:
        return []
    variant_col, metric_col = setup
    data = df[[variant_col, metric_col]].dropna().copy()
    data[metric_col] = _positive_mask(data[metric_col]).astype(float)
    res = ab_test(data, variant_col, metric_col)
    v = max(res.variants, key=lambda x: abs(x.abs_lift))
    pts, lo, hi = v.abs_lift * 100, v.abs_lift_ci[0] * 100, v.abs_lift_ci[1] * 100
    c_pct, t_pct = res.control_mean * 100, v.mean * 100
    noun = _metric_noun(metric_col)
    if v.significant:
        title = f"Variant {v.variant} {'lifts' if pts >= 0 else 'lowers'} {noun} by {abs(pts):.1f} points."
    else:
        title = f"Variant {v.variant} shows no clear effect on {noun}."
    moved = "rose" if pts >= 0 else "fell"
    text = (f"{_cap(noun)} {moved} from {c_pct:.1f}% to {t_pct:.1f}% (95% CI {lo:.1f} to {hi:.1f} points). ")
    if v.significant and not res.srm_detected:
        text += "The difference is significant and traffic was split evenly."
    elif v.significant:
        text += "The difference is significant, but traffic was not split evenly, so check the assignment first."
    elif not res.srm_detected:
        text += "The difference is not statistically significant; traffic was split evenly."
    else:
        text += "The difference is not statistically significant, and traffic was not split evenly."
    importance = 0.75 if res.srm_detected else (0.55 + min(abs(v.rel_lift or 0.0), 0.5) * 0.5 if v.significant else 0.3)
    levels = [res.control] + [x.variant for x in res.variants]
    rates = [c_pct] + [x.mean * 100 for x in res.variants]
    fig = px.bar(x=levels, y=rates, labels={"x": _human(variant_col), "y": f"{noun} rate (%)"},
                 title=f"{_cap(noun)} rate by {_human(variant_col)}")
    return [_finding(
        "ab_test", t, variant_col, label="A/B test", value=f"{pts:+.1f} pts", title=title, text=text,
        metrics={"abs_lift": v.abs_lift, "abs_lift_pts": pts, "ci_low_pts": lo, "ci_high_pts": hi,
                 "confidence_pct": 95.0, "rate_control_pct": c_pct, "rate_variant_pct": t_pct,
                 "p_value": v.p_value, "srm_detected": bool(res.srm_detected), "control": res.control,
                 "variant": v.variant},
        evidence={"variants": [x.model_dump() for x in res.variants], "notes": res.notes},
        chart=_chart(fig), importance=importance,
        method="two-proportion z-test" if res.metric_kind == "binary" else "Welch t-test",
    )]


def _is_sampled(t: TableFrame) -> bool:
    """A frame cut short (``truncated``) or smaller than a known ``total_rows``. total_rows == 0 without
    ``truncated`` means unknown: assume the frame is the whole table."""
    return t.truncated or t.total_rows > len(t.df)


def _total_known(t: TableFrame) -> bool:
    return t.total_rows > len(t.df)


def _sample_note(t: TableFrame) -> str:
    if _total_known(t):
        return f"Based on the first {len(t.df):,} of {t.total_rows:,} rows."
    return f"Based on the first {len(t.df):,} rows of a larger table."


def _sample_metrics(t: TableFrame) -> dict:
    return {"sample_rows": len(t.df), **({"total_rows": t.total_rows} if _total_known(t) else {})}


def _add_sample_note(f: Finding, t: TableFrame) -> Finding:
    return f.model_copy(update={
        "text": f"{f.text} {_sample_note(t)}",
        "metrics": {**f.metrics, **_sample_metrics(t)},
    })


def _data_quality(prepared: list[tuple[TableFrame, pd.DataFrame]]) -> list[Finding]:
    warns = []
    for t, df in prepared:
        try:
            prof = profile_frame(df)
        except Exception as e:  # noqa: BLE001
            log.info("briefing: profile of %s skipped: %s", t.table, e)
            continue
        warns += [(t, w) for w in prof.warnings if w.kind in _WARNING_RANK]
    if not warns:
        return []
    warns.sort(key=lambda tw: _WARNING_RANK[tw[1].kind])
    top = warns[:3]
    n = len(warns)
    severe = any(w.kind == "high_missing" for _, w in warns)
    multi = len({t.table for t, _ in prepared}) > 1
    lines = [f"{_name(t)}: {w.message}" if multi else w.message for t, w in top]
    sampled: list[TableFrame] = []
    for t, _ in top:  # TableFrame is unhashable (it holds a DataFrame), so dedupe by identity
        if _is_sampled(t) and all(t is not u for u in sampled):
            sampled.append(t)
    lines += [f"{_name(t)}: {_sample_note(t)}" if multi else _sample_note(t) for t in sampled]
    first = top[0][0]
    title = "1 data-quality warning to review." if n == 1 else f"{n} data-quality warnings to review."
    return [Finding(
        id=f"data_quality:{first.table}:warnings", kind="data_quality", label="Data quality", value=str(n),
        title=title, text=" ".join(lines),
        metrics={"warning_count": n, "severe": severe},
        evidence={"warnings": [{"table": t.table, "column": w.column, "kind": w.kind, "message": w.message}
                               for t, w in top],
                  "samples": [{"table": t.table, **_sample_metrics(t)}
                              for t in sampled]},
        chart=None, importance=0.55 if severe else 0.05, source=first.source, table=first.table,
        method="profile warnings",
    )]


# ---------------------------------------------------------------------------------------------- entry points


def _safe(name: str, table: str, fn: Callable[[], list[Finding]]) -> list[Finding]:
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - the briefing must never fail because one detector did
        log.info("briefing: %s detector skipped on %s: %s", name, table, e)
        return []


def plan_findings(tables: list[TableFrame]) -> list[Finding]:
    """Run every detector on every table and return the findings, most important first. Never raises."""
    findings: list[Finding] = []
    prepared: list[tuple[TableFrame, pd.DataFrame]] = []
    for t in tables:
        try:
            df = _coerce_dates(t.df)
            r = _roles(df)
        except Exception as e:  # noqa: BLE001
            log.info("briefing: could not read the columns of %s: %s", t.table, e)
            continue
        prepared.append((t, df))
        setup = _safe("ab_test setup", t.table, lambda df=df, r=r: [_ab_setup(df, r)])
        setup = setup[0] if setup else None
        skip = set(setup) if setup else set()
        target = next((c for c in r.binaries if _TARGET.search(str(c))), None)
        group_skip = skip | ({target} if target else set())
        sampled = _is_sampled(t)
        found: list[Finding] = []
        if not sampled:  # absolute totals of a partial table would read as full-table facts
            found += _safe("trend", t.table, lambda t=t, df=df, r=r: _trend(t, df, r))
        found += _safe("seasonality", t.table, lambda t=t, df=df, r=r: _seasonality(t, df, r))
        if not sampled:
            found += _safe("anomalies", t.table, lambda t=t, df=df, r=r: _anomalies(t, df, r))
        found += _safe("group_difference", t.table,
                       lambda t=t, df=df, r=r, s=group_skip: _group_differences(t, df, r, s))
        found += _safe("drivers", t.table, lambda t=t, df=df, r=r, s=skip: _drivers(t, df, r, s))
        found += _safe("ab_test", t.table, lambda t=t, df=df, r=r, s=setup: _ab(t, df, r, s))
        findings += [_add_sample_note(f, t) for f in found] if sampled else found
    findings += _safe("data_quality", "all tables", lambda: _data_quality(prepared))
    return sorted(findings, key=lambda f: -f.importance)


def headline_for(findings: list[Finding], labels: dict[tuple[str, str], str] | None = None) -> tuple[str, str]:
    """(headline, subtitle) for the briefing: the top finding's title and the tables it covers. ``labels`` names a
    (source, table) differently (a combined dataset by its name rather than its view)."""
    if not findings:
        return "Nothing stands out yet.", "Ask a question to dig in."
    labels = labels or {}
    names = list(dict.fromkeys(labels.get((f.source, f.table), f.table) for f in findings))
    return findings[0].title, f"Here's what else stands out in your {_join_names(names)}."

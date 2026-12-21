"""Build a dashboard's data from one table: KPIs, a trend, breakdowns, distributions, relationships and quality.

The output is chart *data*, not Plotly figures, so the frontend can theme the charts and make them interactive
(clicking a bar filters by it, dragging across the trend picks a date range). Filters cross-filter: every chart
reads the rows that pass every filter except its own, so a filtered column's chart still shows all its levels
with the chosen ones highlighted, and the trend still shows the whole timeline with the chosen range shaded.

``prepare`` does the per-table work once (date parsing, column roles, category labels) so it can be cached;
``build`` runs per request on the prepared frame. Every number in the output is finite or ``None``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from adsci.analytics.measures import is_additive, name_tokens
from adsci.analytics.profile import semantic_type

Agg = Literal["sum", "mean", "count"]
Grain = Literal["day", "week", "month", "quarter", "year"]
Scalar = str | int | float | bool

TOP_LEVELS = 10  # bars per breakdown before "Other"
MAX_BREAKDOWNS = 4
MAX_DISTRIBUTIONS = 4
MAX_CORR_COLUMNS = 10
CORR_SAMPLE = 50_000
SCATTER_POINTS = 1_500
SCATTER_GROUPS = 8
HIST_BINS = 30
DISCRETE_MAX = 30  # an integer column with at most this many distinct values gets one bar per value
SPLIT_LEVELS = 5
PIVOT_LEVELS = 8
MAX_POINTS = 2_000  # a finer grain than this many periods is coarsened
MAX_MISSING = 8
OTHER = "Other"
GRAINS: tuple[Grain, ...] = ("day", "week", "month", "quarter", "year")
_FREQ = {"day": "D", "week": "W-SUN", "month": "M", "quarter": "Q", "year": "Y"}
_GRAIN_NOUN = {"day": "day", "week": "week", "month": "month", "quarter": "quarter", "year": "year"}
_MEASURE_PATTERNS = ["revenue", "amount", "sales", "total", "price", "value", "spend"]
_MONEY = re.compile(r"revenue|amount|sales|price|spend|cost|income|profit|gmv|value", re.IGNORECASE)
_RATE = {"rate", "ratio", "pct", "percent", "percentage", "share"}
_WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: str
    values: list[Scalar] = Field(min_length=1, max_length=200)


class DashboardQuery(BaseModel):
    """What the dashboard shows. Every field is optional: an empty query is the automatic dashboard of the
    workspace's main table."""

    model_config = ConfigDict(extra="forbid")
    source: str | None = None
    table: str | None = None
    filters: list[Filter] = Field(default_factory=list, max_length=20)
    date_from: date | None = None
    date_to: date | None = None
    measure: str | None = None
    agg: Agg | None = None
    grain: Grain | None = None
    split: str | None = None
    reload: bool = False


class DashboardError(ValueError):
    """The query names a column or option the table doesn't have (answered as 422)."""


# ---------------------------------------------------------------------------------------------- preparation


@dataclass
class Prepared:
    """One table, parsed and typed once. ``labels`` holds each category column's values as display strings."""

    df: pd.DataFrame
    semantic: dict[str, str]
    ids: list[str]
    numerics: list[str]
    categoricals: list[str]
    dates: list[str]
    measure: str | None
    labels: dict[str, pd.Series] = field(default_factory=dict)
    duplicates: int = 0
    periods: set[str] = field(default_factory=set)


def _label(v: object) -> str | None:
    """A category value as the string the UI shows and sends back as a filter value."""
    if v is None or (isinstance(v, float) and math.isnan(v)) or v is pd.NaT:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, bool | np.bool_):
        return "True" if v else "False"
    if isinstance(v, float | np.floating) and float(v).is_integer():
        return str(int(v))
    if isinstance(v, pd.Timestamp):
        return v.isoformat()
    return str(v)


# Text columns that name periods ("2024", "2024-03", "2024-03-01", "2024-Q1"): ISO order is time order.
_PERIOD = re.compile(r"^\d{4}(-(\d{2}(-\d{2})?|Q[1-4]))?$")


def _is_period(labels: pd.Series) -> bool:
    uniq = pd.unique(labels.dropna())
    return len(uniq) > 0 and all(_PERIOD.match(str(u)) for u in uniq)


def _labels(s: pd.Series) -> pd.Series:
    """Map each value to its label through the distinct values (fast on long columns)."""
    uniq = pd.unique(s.dropna())
    return s.map({u: _label(u) for u in uniq})


def prepare(df: pd.DataFrame) -> Prepared:
    # Imported here: the planner pulls in plotly and the model libraries, which app startup must not wait for.
    from adsci.briefing.planner import _coerce_dates, _is_id_like

    df = _coerce_dates(df.reset_index(drop=True))
    df.columns = [str(c) for c in df.columns]
    sem = {c: semantic_type(df[c]) for c in df.columns}
    ids = [c for c in df.columns if _is_id_like(df[c], sem[c])]
    numerics = [c for c in df.columns if sem[c] == "numeric" and c not in ids]
    for c in numerics:  # an infinity is no number to chart; treat it as missing
        if pd.api.types.is_float_dtype(df[c]):
            df[c] = df[c].replace([np.inf, -np.inf], np.nan)
    dates = [c for c in df.columns if sem[c] == "datetime" and df[c].notna().any()]
    cats = [c for c in df.columns if sem[c] in ("categorical", "boolean") and c not in ids
            and df[c].nunique(dropna=True) >= 2]
    labels = {c: _labels(df[c]) for c in cats}
    periods = {c for c in cats if _is_period(labels[c])}
    # Real categories before period columns (the trend already covers time), readable ones (2-12 levels)
    # first, then by fewest levels.
    cats.sort(key=lambda c: (c in periods, not 2 <= df[c].nunique(dropna=True) <= 12, df[c].nunique(dropna=True)))
    measure = None
    for pat in _MEASURE_PATTERNS:
        measure = next((c for c in numerics if pat in c.lower()), None)
        if measure:
            break
    measure = measure or (numerics[0] if numerics else None)
    try:
        duplicates = int(df.duplicated().sum())
    except TypeError:  # unhashable cells (lists from JSON columns)
        duplicates = 0
    return Prepared(df, sem, ids, numerics, cats, dates, measure,
                    labels=labels, duplicates=duplicates, periods=periods)


# ---------------------------------------------------------------------------------------------- helpers


def _num(x: object) -> float | None:
    try:
        f = float(x)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _round(x: object, digits: int = 6) -> float | None:
    f = _num(x)
    return None if f is None else float(f"{f:.{digits}g}")


def _human(col: str) -> str:
    return re.sub(r"[_\s]+", " ", str(col)).strip()


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _format(column: str | None, agg: Agg) -> str:
    if agg == "count" or column is None:
        return "count"
    tokens = set(name_tokens(column))
    if tokens & _RATE:
        return "percent" if "pct" not in tokens and "percent" not in tokens else "number"
    return "money" if _MONEY.search(column) else "number"


def _aggregate(frame: pd.DataFrame, keys, measure: str | None, agg: Agg) -> pd.Series:
    g = frame.groupby(keys, observed=True, sort=False)
    if agg == "count" or measure is None:
        return g.size().astype(float)
    return g[measure].sum(min_count=1) if agg == "sum" else g[measure].mean()


def _total(frame: pd.DataFrame, measure: str | None, agg: Agg) -> float | None:
    if agg == "count" or measure is None:
        return float(len(frame))
    s = frame[measure].dropna()
    if s.empty:
        return None
    return _num(s.sum() if agg == "sum" else s.mean())


def _auto_grain(span_days: float) -> Grain:
    if span_days <= 62:
        return "day"
    if span_days <= 370:
        return "week"
    if span_days <= 6 * 366:
        return "month"
    return "year"


def _periods(dates: pd.Series, grain: Grain) -> pd.Series:
    return dates.dt.to_period(_FREQ[grain])


def _plural(noun: str) -> str:
    return noun if noun.lower().endswith("s") else f"{noun}s"


# ---------------------------------------------------------------------------------------------- the build


@dataclass
class _Ctx:
    p: Prepared
    q: DashboardQuery
    measure: str | None
    agg: Agg
    date: str | None
    grain: Grain | None
    masks: dict[str, pd.Series]

    def rows(self, *, skip: str | None = None) -> pd.DataFrame:
        """The rows passing every filter except ``skip`` (a column, or "__date__" for the date range)."""
        keep = pd.Series(True, index=self.p.df.index)
        for k, m in self.masks.items():
            if k != skip:
                keep &= m
        return self.p.df[keep]


def _validate(p: Prepared, q: DashboardQuery) -> None:
    cols = set(p.df.columns)
    for f in q.filters:
        if f.column not in cols:
            raise DashboardError(f"There's no column '{f.column}' to filter on.")
    if q.measure is not None and q.measure not in p.numerics:
        raise DashboardError(f"'{q.measure}' isn't a numeric column of this table.")
    if q.split is not None and q.split not in p.categoricals:
        raise DashboardError(f"'{q.split}' isn't a category column of this table.")
    if q.date_from and q.date_to and q.date_from > q.date_to:
        raise DashboardError("The date range ends before it starts.")


def _masks(p: Prepared, q: DashboardQuery, date_col: str | None) -> dict[str, pd.Series]:
    masks: dict[str, pd.Series] = {}
    for f in q.filters:
        wanted = {_label(v) for v in f.values}
        labels = p.labels.get(f.column)
        if labels is None:
            labels = _labels(p.df[f.column])
        m = labels.isin(wanted)
        masks[f.column] = m if f.column not in masks else masks[f.column] & m
    if date_col and (q.date_from or q.date_to):
        d = p.df[date_col]
        m = d.notna()
        if q.date_from:
            m &= d >= pd.Timestamp(q.date_from)
        if q.date_to:
            m &= d < pd.Timestamp(datetime.combine(q.date_to, time.min)) + pd.Timedelta(days=1)
        masks["__date__"] = m
    return masks


def build(p: Prepared, q: DashboardQuery) -> dict:
    _validate(p, q)
    measure = q.measure or p.measure
    agg: Agg = q.agg or ("sum" if measure and is_additive(measure) else "mean" if measure else "count")
    if measure is None:
        agg = "count"
    date_col = p.dates[0] if p.dates else None
    ctx = _Ctx(p, q, measure, agg, date_col, None, _masks(p, q, date_col))
    filtered = ctx.rows()

    trend = _trend(ctx)
    return {
        "rows": len(filtered),
        "sample_rows": len(p.df),
        "columns": {
            "numeric": p.numerics,
            "category": p.categoricals,
            "date": p.dates,
            "id": p.ids,
        },
        "measure": measure,
        "agg": agg,
        "format": _format(measure, agg),
        "date": date_col,
        "grain": ctx.grain,
        "split": q.split,
        "filters": [f.model_dump() for f in q.filters],
        "date_from": q.date_from.isoformat() if q.date_from else None,
        "date_to": q.date_to.isoformat() if q.date_to else None,
        "kpis": _kpis(ctx, filtered, trend),
        "trend": trend,
        "breakdowns": _breakdowns(ctx),
        "distributions": _distributions(p, filtered, measure),
        "correlation": _correlation(p, filtered),
        "scatter": _scatter(p, filtered),
        "pivot": _pivot(ctx, filtered),
        "quality": _quality(p),
    }


# ---------------------------------------------------------------------------------------------- trend


def _trend(ctx: _Ctx) -> dict | None:
    if ctx.date is None:
        return None
    frame = ctx.rows(skip="__date__")
    d = frame[ctx.date].dropna()
    if d.empty:
        return None
    full = ctx.p.df[ctx.date].dropna()
    span = (full.max() - full.min()).total_seconds() / 86400
    grain: Grain = ctx.q.grain or _auto_grain(span)
    while grain != "year" and span / {"day": 1, "week": 7, "month": 30.4, "quarter": 91.3, "year": 365}[grain] > MAX_POINTS:
        grain = GRAINS[GRAINS.index(grain) + 1]
    ctx.grain = grain
    frame = frame.loc[d.index]
    per = _periods(frame[ctx.date], grain)
    all_periods = pd.period_range(_periods(full, grain).min(), _periods(full, grain).max(), freq=_FREQ[grain])
    fill = 0.0 if ctx.agg in ("sum", "count") else None

    def points(sub: pd.DataFrame, keys: pd.Series) -> list[list]:
        vals = _aggregate(sub.assign(_p=keys), "_p", ctx.measure, ctx.agg)
        vals = vals.reindex(all_periods)
        return [[pr.start_time.date().isoformat(), _round(v) if _num(v) is not None else fill]
                for pr, v in vals.items()]

    series = [{"name": _human(ctx.measure) if ctx.measure and ctx.agg != "count" else "Rows", "points": points(frame, per)}]
    split = None
    if ctx.q.split:
        labels = ctx.p.labels[ctx.q.split].loc[frame.index]
        top = _aggregate(frame.assign(_l=labels), "_l", ctx.measure, ctx.agg).sort_values(ascending=False)
        keep = [str(k) for k in top.index[:SPLIT_LEVELS]]
        series = []
        for name in keep:
            sel = labels == name
            series.append({"name": name, "points": points(frame[sel], per[sel])})
        rest = labels.notna() & ~labels.isin(keep)
        if rest.any():
            series.append({"name": OTHER, "points": points(frame[rest], per[rest])})
        split = ctx.q.split
    last = full.max()
    end = pd.Period(last, freq=_FREQ[grain]).end_time.normalize()
    return {
        "date": ctx.date,
        "grain": grain,
        "split": split,
        "series": series,
        "min": full.min().date().isoformat(),
        "max": last.date().isoformat(),
        # The last period is partial when the data stops before its end; the UI dashes it.
        "partial_last": bool(last.normalize() < end),
    }


# ---------------------------------------------------------------------------------------------- KPIs


def _id_noun(col: str) -> str:
    words = [w for w in name_tokens(col) if w not in ("id", "key", "uuid", "guid")]
    return _cap(_plural(" ".join(words))) if words else "Distinct ids"


def _kpis(ctx: _Ctx, filtered: pd.DataFrame, trend: dict | None) -> list[dict]:
    p, agg, measure = ctx.p, ctx.agg, ctx.measure
    out: list[dict] = []
    grain = trend["grain"] if trend else None

    def delta_and_spark(col: str | None, a: Agg) -> tuple[float | None, str | None, list[float] | None]:
        """Change of the last full period vs the one before, and the last 24 periods as a sparkline."""
        if not trend or ctx.date is None or grain is None:
            return None, None, None
        frame = filtered[filtered[ctx.date].notna()]
        if frame.empty:
            return None, None, None
        per = _periods(frame[ctx.date], grain)
        vals = _aggregate(frame.assign(_p=per), "_p", col, a).sort_index()
        # The periods the data covers, cut to the date filter: a range that stops in 2024 ends its
        # sparkline and its "previous period" in 2024, not in empty months after it.
        full = p.df[ctx.date].dropna()
        lo, hi = full.min(), full.max()
        if ctx.q.date_from:
            lo = max(lo, pd.Timestamp(ctx.q.date_from))
        if ctx.q.date_to:
            hi = min(hi, pd.Timestamp(ctx.q.date_to))
        freq = _FREQ[grain]
        rng = pd.period_range(pd.Period(lo, freq=freq), pd.Period(hi, freq=freq), freq=freq)
        vals = vals.reindex(rng, fill_value=0.0 if a in ("sum", "count") else np.nan)
        spark = [_round(v) for v in vals.tail(24).to_numpy()]
        if hi.normalize() < pd.Period(hi, freq=freq).end_time.normalize():  # the last period is cut short
            vals = vals.iloc[:-1]
        if len(vals) < 2:
            return None, None, spark
        cur, prev = _num(vals.iloc[-1]), _num(vals.iloc[-2])
        if cur is None or not prev:
            return None, None, spark
        label = f"vs previous {_GRAIN_NOUN[grain]}"
        return _round((cur - prev) / abs(prev), 4), label, spark

    if measure and agg != "count":
        d, dl, sp = delta_and_spark(measure, agg)
        out.append({"id": "measure", "label": f"{'Total' if agg == 'sum' else 'Average'} {_human(measure)}",
                    "value": _round(_total(filtered, measure, agg)), "format": _format(measure, agg),
                    "delta": d, "delta_label": dl, "spark": sp})
    d, dl, sp = delta_and_spark(None, "count")
    out.append({"id": "rows", "label": "Rows", "value": float(len(filtered)), "format": "count",
                "delta": d, "delta_label": dl, "spark": sp,
                "of": float(len(p.df)) if len(filtered) != len(p.df) else None})
    if measure and agg == "sum" and len(filtered):
        out.append({"id": "per_row", "label": f"Average {_human(measure)}",
                    "value": _round(filtered[measure].mean()), "format": _format(measure, "mean"),
                    "delta": None, "delta_label": None, "spark": None})
    entity = next((c for c in p.ids if 0 < filtered[c].nunique(dropna=True) < 0.9 * max(len(filtered), 1)), None)
    if entity:
        out.append({"id": f"distinct:{entity}", "label": _id_noun(entity),
                    "value": float(filtered[entity].nunique(dropna=True)), "format": "count",
                    "delta": None, "delta_label": None, "spark": None})
    second = next((c for c in p.numerics if c != measure and is_additive(c)), None)
    if second and len(out) < 5:
        d, dl, sp = delta_and_spark(second, "sum")
        out.append({"id": f"sum:{second}", "label": f"Total {_human(second)}",
                    "value": _round(_total(filtered, second, "sum")), "format": _format(second, "sum"),
                    "delta": d, "delta_label": dl, "spark": sp})
    return out[:5]


# ---------------------------------------------------------------------------------------------- breakdowns


def _breakdowns(ctx: _Ctx) -> list[dict]:
    p = ctx.p
    filtered_cols = [f.column for f in ctx.q.filters if f.column in p.categoricals]
    cols = list(dict.fromkeys(filtered_cols + [c for c in p.categoricals if c != ctx.q.split]))
    if ctx.q.split:
        cols.append(ctx.q.split)
    cols = list(dict.fromkeys(cols))[:max(MAX_BREAKDOWNS, len(filtered_cols))]
    selected = {f.column: [_label(v) for v in f.values] for f in ctx.q.filters}
    out = []
    for c in cols:
        frame = ctx.rows(skip=c)
        labels = p.labels[c].loc[frame.index]
        frame = frame.assign(_l=labels)[labels.notna()]
        if frame.empty:
            out.append({"column": c, "bars": [], "other": None, "levels": 0, "selected": selected.get(c, []),
                        "timeline": c in p.periods})
            continue
        vals = _aggregate(frame, "_l", ctx.measure, ctx.agg)
        total = _num(vals.sum()) if ctx.agg in ("sum", "count") else None
        timeline = c in p.periods
        if timeline:
            # The latest periods in time order. Earlier ones are left out rather than summed into one
            # bar that would dwarf the rest; the trend shows the whole timeline.
            vals = vals.sort_index()
            top, rest = vals.iloc[-TOP_LEVELS:], vals.iloc[:0]
        else:
            vals = vals.sort_values(ascending=False)
            top, rest = vals.iloc[:TOP_LEVELS], vals.iloc[TOP_LEVELS:]
        other = None
        if len(rest):
            if ctx.agg == "mean":
                other = _round(frame[~frame["_l"].isin(top.index)][ctx.measure].mean())
            else:
                other = _round(rest.sum())
        out.append({
            "column": c,
            "bars": [{"label": str(k), "value": _round(v),
                      "share": _round(v / total, 4) if total and _num(v) is not None else None}
                     for k, v in top.items()],
            "other": other,
            "levels": int(len(vals)),
            "selected": selected.get(c, []),
            "timeline": timeline,
        })
    return out


# ---------------------------------------------------------------------------------------------- distributions


def _distributions(p: Prepared, filtered: pd.DataFrame, measure: str | None) -> list[dict]:
    cols = ([measure] if measure else []) + [c for c in p.numerics if c != measure]
    out = []
    for c in cols[:MAX_DISTRIBUTIONS]:
        s = pd.to_numeric(filtered[c], errors="coerce").dropna()
        s = s[np.isfinite(s)]
        if s.empty:
            continue
        stats = {k: _round(v) for k, v in {
            "mean": s.mean(), "median": s.median(), "p25": s.quantile(0.25), "p75": s.quantile(0.75),
            "min": s.min(), "max": s.max(), "std": s.std() if len(s) > 1 else 0.0}.items()}
        integer = bool((s == s.round()).all())
        if integer and s.nunique() <= DISCRETE_MAX:
            vc = s.value_counts().sort_index()
            bins = [{"lo": _round(v - 0.5), "hi": _round(v + 0.5), "count": int(n)} for v, n in vc.items()]
            clipped = 0
        else:
            lo, hi = float(s.quantile(0.005)), float(s.quantile(0.995))
            if not hi > lo:
                lo, hi = float(s.min()), float(s.max())
            if not hi > lo:
                hi = lo + 1.0
            inside = s[(s >= lo) & (s <= hi)]
            counts, edges = np.histogram(inside, bins=HIST_BINS, range=(lo, hi))
            bins = [{"lo": _round(edges[i]), "hi": _round(edges[i + 1]), "count": int(n)} for i, n in enumerate(counts)]
            clipped = int(len(s) - len(inside))
        out.append({"column": c, "bins": bins, "stats": stats, "count": int(len(s)), "clipped": clipped,
                    "format": _format(c, "sum")})
    return out


# ---------------------------------------------------------------------------------------------- relationships


def _corr_columns(p: Prepared, frame: pd.DataFrame) -> list[str]:
    usable = [c for c in p.numerics if frame[c].notna().sum() >= 10 and frame[c].nunique(dropna=True) > 1]
    return usable[:MAX_CORR_COLUMNS]


def _correlation(p: Prepared, filtered: pd.DataFrame) -> dict | None:
    cols = _corr_columns(p, filtered)
    if len(cols) < 2:
        return None
    sample = filtered[cols]
    if len(sample) > CORR_SAMPLE:
        sample = sample.sample(CORR_SAMPLE, random_state=0)
    m = sample.apply(pd.to_numeric, errors="coerce").corr()
    return {"columns": cols, "matrix": [[_round(m.loc[a, b], 4) for b in cols] for a in cols]}


def _scatter(p: Prepared, filtered: pd.DataFrame) -> dict | None:
    cols = _corr_columns(p, filtered)
    if len(cols) < 2:
        return None
    m = filtered[cols].apply(pd.to_numeric, errors="coerce").corr().abs()
    best, pair = -1.0, None
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            r = _num(m.loc[a, b])
            if r is not None and r > best:
                best, pair = r, (a, b)
    if pair is None:
        return None
    x, y = pair
    color = next((c for c in p.categoricals if 2 <= filtered[c].nunique(dropna=True) <= SCATTER_GROUPS), None)
    frame = filtered[[x, y] + ([color] if color else [])].dropna(subset=[x, y])
    if len(frame) < 3:
        return None
    r = _round(frame[x].astype(float).corr(frame[y].astype(float)), 4)
    slope = intercept = None
    if frame[x].nunique() > 1:
        slope, intercept = (_round(v) for v in np.polyfit(frame[x].astype(float), frame[y].astype(float), 1))
    shown = frame.sample(SCATTER_POINTS, random_state=0) if len(frame) > SCATTER_POINTS else frame
    groups = p.labels[color].loc[shown.index] if color else None
    return {
        "x": x, "y": y, "r": r, "slope": slope, "intercept": intercept, "color": color, "n": int(len(frame)),
        "points": [[_round(a), _round(b), (None if groups is None else groups.loc[i])]
                   for i, a, b in zip(shown.index, shown[x], shown[y], strict=True)],
    }


def _pivot(ctx: _Ctx, filtered: pd.DataFrame) -> dict | None:
    p = ctx.p
    if filtered.empty:
        return None
    cats = [c for c in p.categoricals if c != ctx.q.split] or p.categoricals
    if len(cats) >= 2:
        a, b = cats[0], cats[1]
        ra, rb = p.labels[a].loc[filtered.index], p.labels[b].loc[filtered.index]
        frame = filtered.assign(_a=ra, _b=rb).dropna(subset=["_a", "_b"])
        rows = _aggregate(frame, "_a", ctx.measure, ctx.agg).sort_values(ascending=False).index[:PIVOT_LEVELS]
        cols = _aggregate(frame, "_b", ctx.measure, ctx.agg)
        cols = (sorted(cols.index)[-PIVOT_LEVELS:] if b in p.periods
                else cols.sort_values(ascending=False).index[:PIVOT_LEVELS])
        frame = frame[frame["_a"].isin(rows) & frame["_b"].isin(cols)]
        kind, row_name, col_name = "categories", a, b
        rows, cols = [str(r) for r in rows], [str(c) for c in cols]
    elif ctx.date:
        d = filtered[ctx.date]
        frame = filtered[d.notna()]
        if frame.empty:
            return None
        d = frame[ctx.date]
        hourly = (d.dt.hour != 0).mean() > 0.1
        frame = frame.assign(_a=d.dt.day_of_week.map(dict(enumerate(_WEEKDAYS))),
                             _b=(d.dt.hour.map(lambda h: f"{h:02d}:00") if hourly
                                 else d.dt.month.map(lambda m: _MONTHS[m - 1])))
        rows = _WEEKDAYS
        cols = [f"{h:02d}:00" for h in range(24)] if hourly else _MONTHS
        present = set(frame["_b"])
        cols = [c for c in cols if c in present]
        kind, row_name, col_name = "calendar", "weekday", "hour" if hourly else "month"
    else:
        return None
    vals = _aggregate(frame, ["_a", "_b"], ctx.measure, ctx.agg)
    matrix = [[_round(vals.get((r, c))) for c in cols] for r in rows]
    if all(v is None for row in matrix for v in row):
        return None
    return {"kind": kind, "rows_label": row_name, "cols_label": col_name, "rows": list(rows), "cols": list(cols),
            "matrix": matrix}


# ---------------------------------------------------------------------------------------------- quality


def _quality(p: Prepared) -> dict:
    n = len(p.df)
    missing = []
    if n:
        pct = p.df.isna().mean().sort_values(ascending=False)
        missing = [{"column": str(c), "pct": _round(v, 4)} for c, v in pct.items() if v > 0][:MAX_MISSING]
    types: dict[str, int] = {}
    for s in p.semantic.values():
        types[s] = types.get(s, 0) + 1
    complete = _round(1 - float(p.df.isna().to_numpy().mean()), 4) if n and len(p.df.columns) else None
    return {"columns": len(p.df.columns), "duplicates": p.duplicates, "missing": missing, "types": types,
            "complete": complete}

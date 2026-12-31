"""Customer value: RFM scores and segments, and how concentrated value is.

RFM scores each customer 1-5 on Recency (days since last purchase, recent = 5), Frequency (number of purchases)
and Monetary value (total spend), by quintile of rank, so ties and skew can't empty a bin. Customers are then
named with the usual RFM segments (Champions, Loyal, At risk, ...), and each segment's share of customers and of
revenue is reported.

Concentration: the share of total value held by the top 1%, 10% and 20% of entities, how many entities make up
50% and 80% of it, the Gini coefficient and the Lorenz curve.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from pydantic import BaseModel

# (segment, rule on r and fm = mean of f and m scores), checked in order.
_SEGMENTS: list[tuple[str, str]] = [
    ("Champions", "r >= 4 and fm >= 4"),
    ("Loyal", "r >= 3 and fm >= 3.5"),
    ("Potential loyalists", "r >= 4 and fm >= 2"),
    ("New", "r >= 4"),
    ("Needs attention", "r == 3 and fm >= 2"),
    ("At risk", "r <= 2 and fm >= 3.5"),
    ("About to sleep", "r == 3"),
    ("Hibernating", "r == 2"),
    ("Lost", "True"),
]


class RFMSegment(BaseModel):
    segment: str
    customers: int
    share_of_customers: float
    revenue: float
    share_of_revenue: float
    avg_recency_days: float
    avg_frequency: float
    avg_monetary: float


class RFMResult(BaseModel):
    as_of: str
    customers: int
    total_revenue: float
    segments: list[RFMSegment]
    score_table: list[list]  # [r, f, m, customers]
    warnings: list[str] = []
    interpretation: str = ""


def _naive_dates(s: pd.Series) -> pd.Series:
    """Parse dates (mixed offsets allowed) to naive UTC timestamps."""
    return pd.to_datetime(s, errors="coerce", utc=True).dt.tz_convert(None)


def _score(x: pd.Series, higher_is_better: bool = True) -> pd.Series:
    # Tied values share an average rank, so identical customers always get the same score (bins may be uneven).
    r = x.rank(method="average", ascending=higher_is_better, pct=True)
    return np.ceil(r * 5).clip(1, 5).astype(int)


def rfm_analysis(
    df: pd.DataFrame, customer_col: str, date_col: str, value_col: str, as_of: str | None = None
) -> RFMResult:
    for c in (customer_col, date_col, value_col):
        if c not in df.columns:
            raise ValueError(f"Column '{c}' not found.")
    data = df[[customer_col, date_col, value_col]].copy()
    data[date_col] = _naive_dates(data[date_col])
    data[value_col] = pd.to_numeric(data[value_col], errors="coerce")
    data = data.dropna()
    if data.empty:
        raise ValueError(f"No rows with a valid date in '{date_col}' and a number in '{value_col}'.")
    if as_of:
        ref = pd.Timestamp(as_of)
        ref = ref.tz_convert(None) if ref.tzinfo is not None else ref
    else:
        ref = data[date_col].max() + pd.Timedelta(days=1)
    data = data[data[date_col] <= ref]
    g = data.groupby(customer_col)
    rfm = pd.DataFrame({
        "recency": (ref - g[date_col].max()).dt.days.astype(float),
        "frequency": g.size().astype(float),
        "monetary": g[value_col].sum().astype(float),
    })
    if len(rfm) < 10:
        raise ValueError("RFM needs at least 10 customers.")
    warns: list[str] = []
    if rfm["frequency"].max() == 1:
        warns.append("Every customer has one purchase, so frequency carries no information. Check that each row is "
                     "one purchase and that customer_col identifies customers.")
    r = _score(rfm["recency"], higher_is_better=False)
    f, m = _score(rfm["frequency"]), _score(rfm["monetary"])
    fm = (f + m) / 2
    seg = pd.Series("Lost", index=rfm.index)
    assigned = pd.Series(False, index=rfm.index)
    for name, rule in _SEGMENTS:
        mask = pd.eval(rule, local_dict={"r": r, "fm": fm}) if rule != "True" else pd.Series(True, index=rfm.index)
        mask = pd.Series(mask, index=rfm.index).astype(bool) & ~assigned
        seg[mask] = name
        assigned |= mask
    total = float(rfm["monetary"].sum())
    out = []
    for name, _ in _SEGMENTS:
        sel = rfm[seg == name]
        if sel.empty:
            continue
        out.append(RFMSegment(
            segment=name, customers=len(sel), share_of_customers=len(sel) / len(rfm), revenue=float(sel["monetary"].sum()),
            share_of_revenue=float(sel["monetary"].sum()) / total if total else 0.0,
            avg_recency_days=float(sel["recency"].mean()), avg_frequency=float(sel["frequency"].mean()),
            avg_monetary=float(sel["monetary"].mean()),
        ))
    table = (pd.DataFrame({"r": r, "f": f, "m": m}).value_counts().reset_index(name="n")
             .sort_values(["r", "f", "m"], ascending=False))
    top = max(out, key=lambda s: s.share_of_revenue)
    risk = next((s for s in out if s.segment == "At risk"), None)
    parts = [f"{len(rfm):,} customers as of {ref:%Y-%m-%d}. {top.segment} ({top.share_of_customers:.0%} of customers) "
             f"bring {top.share_of_revenue:.0%} of revenue."]
    if risk:
        parts.append(f"At risk: {risk.customers:,} once-valuable customers ({risk.share_of_revenue:.0%} of revenue) "
                     f"who last bought {risk.avg_recency_days:.0f} days ago on average.")
    return RFMResult(
        as_of=f"{ref:%Y-%m-%d}", customers=len(rfm), total_revenue=total, segments=out,
        score_table=table.head(125).to_numpy().tolist(), warnings=warns, interpretation=" ".join(parts),
    )


class ConcentrationResult(BaseModel):
    value_col: str
    entity_col: str | None
    entities: int
    total: float
    top_shares: dict[str, float]  # "top 1%" -> share of total
    entities_for_50: int
    entities_for_80: int
    gini: float
    hhi: float  # Herfindahl-Hirschman index of shares, 0..1
    lorenz: list[tuple[float, float]]  # (share of entities, share of value), poorest first
    warnings: list[str] = []
    interpretation: str = ""


def concentration(df: pd.DataFrame, value_col: str, entity_col: str | None = None) -> ConcentrationResult:
    if value_col not in df.columns or (entity_col and entity_col not in df.columns):
        raise ValueError("Column not found.")
    v = pd.to_numeric(df[value_col], errors="coerce")
    if entity_col:
        v = v.groupby(df[entity_col]).sum(min_count=1)
    warns: list[str] = []
    inf = int(np.isinf(v).sum())
    if inf:
        warns.append(f"{inf:,} infinite values were left out.")
    v = v[np.isfinite(v)]
    neg = int((v < 0).sum())
    if neg:
        warns.append(f"{neg:,} negative values (refunds, losses) were left out; concentration needs non-negative values.")
        v = v[v >= 0]
    if len(v) < 2 or v.sum() <= 0:
        raise ValueError("Concentration needs at least 2 entities with a positive total.")
    x = np.sort(v.to_numpy(dtype=float))[::-1]
    total = float(x.sum())
    cum = np.cumsum(x) / total
    n = len(x)
    shares = {}
    for pct in (1, 10, 20, 50):
        k = max(1, int(np.ceil(n * pct / 100)))
        shares[f"top {pct}%"] = float(cum[k - 1])
    asc = x[::-1]
    gini = float((2 * np.sum(np.arange(1, n + 1) * asc) / (n * asc.sum())) - (n + 1) / n)
    hhi = float(np.sum((x / total) ** 2))
    lc = np.concatenate([[0.0], np.cumsum(asc) / total])
    idx = np.unique(np.linspace(0, n, min(n + 1, 101)).round().astype(int))
    lorenz = [(float(i / n), float(lc[i])) for i in idx]
    e50, e80 = int(np.searchsorted(cum, 0.5) + 1), int(np.searchsorted(cum, 0.8) + 1)
    who = entity_col or "rows"
    interp = (f"The top 20% of {who} hold {shares['top 20%']:.0%} of {value_col} (top 1%: {shares['top 1%']:.0%}). "
              f"{e80:,} of {n:,} {who} ({e80 / n:.0%}) make up 80%. Gini = {gini:.2f} (0 = equal, 1 = one holds all).")
    return ConcentrationResult(
        value_col=value_col, entity_col=entity_col, entities=n, total=total, top_shares=shares, entities_for_50=e50,
        entities_for_80=e80, gini=gini, hhi=hhi, lorenz=lorenz, warnings=warns, interpretation=interp,
    )

"""Draft column descriptions from the data itself, for the user to correct.

Every phrase is computed from the values (type, range, distinct values), never guessed by a model, so a draft is
plain but never wrong about the data. What a column *means* is the user's to add.
"""

from __future__ import annotations

import math

import pandas as pd

from adsci.analytics.profile import profile_frame

MAX_EXAMPLES = 4
MAX_EXAMPLE_CHARS = 24


def _num(x: float) -> str:
    if not math.isfinite(x):
        return str(x)
    if float(x).is_integer() and abs(x) < 1e15:
        return f"{int(x):,}"
    return f"{x:,.4g}" if abs(x) >= 1 else f"{x:.3g}"


def _examples(top_values: list[dict]) -> str:
    vals = []
    for t in top_values[:MAX_EXAMPLES]:
        v = str(t["value"])
        vals.append(v if len(v) <= MAX_EXAMPLE_CHARS else v[: MAX_EXAMPLE_CHARS - 1] + "…")
    return ", ".join(vals)


def _date_range(s: pd.Series) -> str | None:
    d = pd.to_datetime(s, errors="coerce").dropna()
    if d.empty:
        return None
    lo, hi = d.min(), d.max()
    fmt = "%Y-%m-%d" if (lo.normalize() == lo and hi.normalize() == hi) else "%Y-%m-%d %H:%M"
    return f"{lo.strftime(fmt)} to {hi.strftime(fmt)}"


def draft_descriptions(df: pd.DataFrame) -> dict[str, str]:
    """Column -> a one-line, data-derived description."""
    if df.empty:
        return {str(c): "No rows to describe yet." for c in df.columns}
    profile = profile_frame(df, max_categories=MAX_EXAMPLES)
    out: dict[str, str] = {}
    for c in profile.columns:
        s = df[c.name]
        if c.semantic == "id":
            unique = c.n_unique >= int(s.notna().sum())
            text = "Identifier" + (" (unique per row)" if unique else f" ({c.n_unique:,} distinct values)")
        elif c.semantic == "datetime":
            span = _date_range(s)
            text = f"Date, {span}" if span else "Date"
        elif c.semantic == "boolean":
            text = "Yes/no flag" + (f" ({_examples(c.top_values)})" if c.top_values else "")
        elif c.semantic == "numeric" and c.stats:
            st = c.stats
            text = f"Number, {_num(st['min'])} to {_num(st['max'])} (median {_num(st['median'])})"
        elif c.semantic == "categorical":
            text = f"Category, {c.n_unique:,} value{'s' if c.n_unique != 1 else ''}"
            if c.top_values:
                text += f" (most common: {_examples(c.top_values)})"
        else:
            span = _date_range(s) if s.dtype == object and c.n_unique > 0 else None
            if span and pd.to_datetime(s, errors="coerce").notna().mean() > 0.9:
                text = f"Date stored as text, {span}"
            else:
                text = f"Text, {c.n_unique:,} distinct values"
                if c.top_values:
                    text += f" (e.g. {_examples(c.top_values[:2])})"
        if c.missing_pct >= 1:
            text += f"; {c.missing_pct:.0f}% missing"
        out[c.name] = text + "."
    return out

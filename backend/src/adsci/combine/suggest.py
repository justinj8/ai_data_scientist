"""Match suggestions for a join: which columns to match on, and whether to summarize one side first.

Pure: DataFrames in, models out. No I/O. The frames are ROW samples (up to 5,000 rows per table); value overlap uses
up to ``MAX_DISTINCT`` distinct values per column and rows-per-key is computed from the sampled rows.

A candidate pair scores 0..1 as a weighted sum of five components:

    name      0.30  normalized name similarity (``customer_id`` ~ ``CustomerID``)
    overlap   0.40  share of the smaller side's distinct values found on the other side
    type      0.10  type compatibility (same type 1.0, number vs text or date vs text 0.5)
    key       0.10  one side's values are (nearly) unique, i.e. the column looks like a key (related names only)
    grain     0.10  a date column paired with a month/quarter/year/week text column, or an integer year column,
              on either side (overlap measured on the bucketed dates)

Overlap between differently named columns is discounted, because small integer ids and common dates coincide by chance.

Column types come from the recipe catalog when given (the types recipes are validated against), so accepting a
suggestion can't be refused for a type the sample alone would have guessed differently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

import pandas as pd
from pydantic import BaseModel

from adsci.analytics.measures import ID_NAME, is_additive
from adsci.analytics.profile import semantic_type
from adsci.combine.recipe import Bucket, GroupKey, Measure, recipe_type
from adsci.data.identifiers import normalize_identifier

MAX_DISTINCT = 5000
W_NAME, W_OVERLAP, W_TYPE, W_KEY, W_GRAIN = 0.30, 0.40, 0.10, 0.10, 0.10
MIN_OVERLAP = 0.05  # below this the columns share nothing worth proposing
MIN_SCORE = 0.2  # weaker pairs are noise and are not returned
COINCIDENCE = 0.1  # factor on the overlap of differently named columns
RELATED = 0.6  # names at least this alike are taken to name the same thing
MIN_KEY_SCORE = 0.5  # a pair must score this to be pre-filled as a match key
MAX_KEYS = 3
GRAIN_SHARE = 0.8  # share of a text column's distinct values that must fit a grain pattern
_GENERIC = {"id", "key", "code", "no", "num", "number", "ref"}

_GRAINS: dict[str, tuple[re.Pattern[str], str]] = {
    "month": (re.compile(r"\d{4}-(0[1-9]|1[0-2])"), "%Y-%m"),
    "quarter": (re.compile(r"\d{4}-Q[1-4]"), ""),
    "year": (re.compile(r"\d{4}"), "%Y"),
    "week": (re.compile(r"\d{4}-W(0[1-9]|[1-4]\d|5[0-3])"), ""),
}


class Suggestion(BaseModel):
    left: str
    right: str
    score: float
    overlap: float
    left_bucket: Bucket | None = None
    right_bucket: Bucket | None = None  # set instead of left_bucket when the date is on the right
    reason: str


class SummarizeHint(BaseModel):
    side: Literal["left", "right"]
    by: list[GroupKey]
    measures: list[Measure]
    reason: str


@dataclass
class _Col:
    name: str
    series: pd.Series  # full column of the sample, nulls included
    ctype: str

    @property
    def present(self) -> pd.Series:
        return self.series.dropna()


def _bucketed(s: pd.Series, bucket: str) -> pd.Series:
    d = pd.to_datetime(s, errors="coerce").dropna()
    if bucket == "quarter":
        return d.dt.year.astype(str) + "-Q" + d.dt.quarter.astype(str)
    if bucket == "week":
        iso = d.dt.isocalendar()
        return iso["year"].astype(str) + "-W" + iso["week"].astype(str).str.zfill(2)
    return d.dt.strftime(_GRAINS[bucket][1])


def _as_text(s: pd.Series, ctype: str) -> pd.Series:
    """Values as the strings a join would compare (dates as ISO days, whole floats as ints)."""
    s = s.dropna()
    if ctype == "date":
        return pd.to_datetime(s, errors="coerce").dropna().dt.strftime("%Y-%m-%d")
    if pd.api.types.is_float_dtype(s):
        return s.map(lambda v: str(int(v)) if float(v).is_integer() else str(v))
    return s.astype(str).str.strip()


Types = dict[str, str] | None


def _type(df: pd.DataFrame, name: object, types: Types) -> str:
    """A column's recipe type: the catalog's when known, else read from the sample."""
    return (types or {}).get(str(name)) or recipe_type(df[name])


def _candidates(df: pd.DataFrame, types: Types) -> list[_Col]:
    out: list[_Col] = []
    for name in df.columns:
        s = df[name]
        if isinstance(s, pd.DataFrame) or s.notna().sum() == 0:
            continue
        ctype = _type(df, name, types)
        if ctype == "bool":
            continue
        if ctype == "number" and pd.api.types.is_float_dtype(s) and not (s.dropna() % 1 == 0).all():
            continue  # a measure, not a key
        if s.nunique(dropna=True) < 2 and len(s) > 1:
            continue
        out.append(_Col(str(name), s, ctype))
    return out


def _stems(name: str) -> list[str]:
    return [t for t in normalize_identifier(name).split("_") if t and t not in _GENERIC]


def _name_sim(a: str, b: str) -> float:
    """1.0 for the same normalized name; otherwise how alike the names are once ``id``-style suffixes are dropped.

    A bare ``id`` (no stem left) says nothing either way, so it scores a neutral 0.6.
    """
    if normalize_identifier(a) == normalize_identifier(b):
        return 1.0
    sa, sb = _stems(a), _stems(b)
    if not sa or not sb:
        return 0.6
    jac = len(set(sa) & set(sb)) / len(set(sa) | set(sb))
    ratio = SequenceMatcher(None, "_".join(sa), "_".join(sb)).ratio()
    return max(ratio**2, jac)  # squared: chance character overlap between unrelated names is common


def _grain(col: _Col) -> str | None:
    """The grain a text column's values follow (``2025-01`` -> month; whole years such as 2024 -> year), or None."""
    if col.ctype not in ("text", "number"):
        return None
    vals = col.present.drop_duplicates().head(MAX_DISTINCT)
    if vals.empty:
        return None
    if col.ctype == "number":
        ok = pd.api.types.is_integer_dtype(vals) or bool((vals % 1 == 0).all())
        return "year" if ok and bool(vals.between(1900, 2100).all()) else None
    vals = vals.astype(str).str.strip()
    for grain, (pat, _) in _GRAINS.items():
        if vals.map(lambda v, p=pat: p.fullmatch(v) is not None).mean() >= GRAIN_SHARE:
            return grain
    return None


def _distinct(values: pd.Series) -> set[str]:
    return set(values.drop_duplicates().head(MAX_DISTINCT))


def _uniqueness(col: _Col) -> float:
    p = col.present
    return float(p.nunique() / len(p)) if len(p) else 0.0


def _grain_values(col: _Col) -> set[str]:
    return _distinct(_as_text(col.present, "number" if col.ctype == "number" else "text"))


def _score_pair(lc: _Col, rc: _Col, lgrain: str | None, rgrain: str | None) -> Suggestion | None:
    bucket: str | None = None
    right_bucket: str | None = None
    if lc.ctype == "date" and rgrain:
        bucket, ctype_score = rgrain, 1.0
        lvals, rvals = _distinct(_bucketed(lc.present, bucket)), _grain_values(rc)
    elif rc.ctype == "date" and lgrain:
        right_bucket, ctype_score = lgrain, 1.0
        lvals, rvals = _grain_values(lc), _distinct(_bucketed(rc.present, right_bucket))
    elif lc.ctype == rc.ctype:
        ctype_score = 1.0
        lvals, rvals = _distinct(_as_text(lc.present, lc.ctype)), _distinct(_as_text(rc.present, rc.ctype))
    elif {lc.ctype, rc.ctype} in ({"number", "text"}, {"date", "text"}):
        ctype_score = 0.5
        lvals, rvals = _distinct(_as_text(lc.present, lc.ctype)), _distinct(_as_text(rc.present, rc.ctype))
    else:
        return None
    if not lvals or not rvals:
        return None
    overlap = len(lvals & rvals) / min(len(lvals), len(rvals))
    if overlap < MIN_OVERLAP:
        return None

    name = _name_sim(lc.name, rc.name)
    grained = bucket is not None or right_bucket is not None
    related = name >= RELATED or grained
    eff = overlap if related else overlap * COINCIDENCE
    key = 1.0 if related and max(_uniqueness(lc), _uniqueness(rc)) >= 0.95 else 0.0
    score = (
        W_NAME * name + W_OVERLAP * eff + W_TYPE * ctype_score + W_KEY * key + (W_GRAIN if grained else 0.0)
    )

    parts = [f"{overlap:.0%} of values match"]
    if name >= 0.99:
        parts.append("same name")
    elif name >= RELATED and name != 0.6:
        parts.append("similar names")
    if grained:
        grain = bucket or right_bucket
        parts.append(f"dates grouped by {grain} line up with the {grain} values")
    if key:
        parts.append("one side is unique per row")
    return Suggestion(
        left=lc.name,
        right=rc.name,
        score=round(score, 4),
        overlap=round(overlap, 4),
        left_bucket=bucket,
        right_bucket=right_bucket,
        reason=", ".join(parts).capitalize() + ".",  # type: ignore[arg-type]
    )


def _key_frame(df: pd.DataFrame, cols: list[str], buckets: list[str | None]) -> pd.DataFrame:
    parts = {}
    for i, (c, b) in enumerate(zip(cols, buckets, strict=True)):
        s = df[c]
        parts[i] = _bucketed(s, b).reindex(s.index) if b else s
    return pd.DataFrame(parts).dropna()


def _rows_per_key(df: pd.DataFrame, cols: list[str], buckets: list[str | None]) -> float:
    k = _key_frame(df, cols, buckets)
    if k.empty:
        return 1.0
    return len(k) / len(k.drop_duplicates())


def _right_buckets(keys: list[Suggestion]) -> list[str | None]:
    return [k.right_bucket for k in keys]


def _pick_keys(ranked: list[Suggestion], left: pd.DataFrame, right: pd.DataFrame) -> list[Suggestion]:
    """The pairs to pre-fill: the best one, plus more only while the keys still repeat on both sides."""
    chosen: list[Suggestion] = []
    for s in ranked:
        if s.score < MIN_KEY_SCORE or len(chosen) >= MAX_KEYS:
            break
        if any(s.left == c.left or s.right == c.right for c in chosen):
            continue
        chosen.append(s)
        lb = [c.left_bucket for c in chosen]
        lcols, rcols = [c.left for c in chosen], [c.right for c in chosen]
        if (
            _rows_per_key(left, lcols, lb) <= 1.0 + 1e-9
            or _rows_per_key(right, rcols, _right_buckets(chosen)) <= 1.0 + 1e-9
        ):
            break  # these keys already identify one side's rows
    return chosen


def _id_like(left: pd.Series, right: pd.Series) -> bool:
    return any(semantic_type(c) == "id" or ID_NAME.search(str(c.name)) for c in (left, right))


def _measure(col: pd.Series) -> Measure:
    """``sum`` for an additive flow (revenue, units); ``mean`` for a price, a rate or a 0..1 fraction (discount)."""
    vals = col.dropna()
    fraction = pd.api.types.is_float_dtype(col) and not vals.empty and bool(vals.between(0, 1).all())
    return Measure(column=str(col.name), agg="sum" if is_additive(str(col.name)) and not fraction else "mean")


def _hint(keys: list[Suggestion], left: pd.DataFrame, right: pd.DataFrame, ltypes: Types = None,
          rtypes: Types = None) -> SummarizeHint | None:
    if not keys:
        return None
    lavg = _rows_per_key(left, [k.left for k in keys], [k.left_bucket for k in keys])
    ravg = _rows_per_key(right, [k.right for k in keys], _right_buckets(keys))
    if max(lavg, ravg) <= 1.0 + 1e-9:
        return None
    side: Literal["left", "right"] = "left" if lavg >= ravg else "right"
    if side == "left" and ravg <= 1.0 + 1e-9 and all(_id_like(left[k.left], right[k.right]) for k in keys):
        return None  # a lookup: the right table is unique per id, so the left rows should stay as they are
    df, avg, types = (left, lavg, ltypes) if side == "left" else (right, ravg, rtypes)
    by = (
        [GroupKey(column=k.left, bucket=k.left_bucket) for k in keys]
        if side == "left"
        else [GroupKey(column=k.right, bucket=k.right_bucket) for k in keys]
    )
    used = {g.column for g in by}
    measures = [
        _measure(df[c])
        for c in df.columns
        if str(c) not in used and _type(df, c, types) == "number" and semantic_type(df[c]) != "id"
    ] or [Measure(column=by[0].column, agg="count")]
    label = ", ".join(f"{g.column} by {g.bucket}" if g.bucket else g.column for g in by)
    return SummarizeHint(
        side=side,
        by=by,
        measures=measures,
        reason=f"The {side} table has about {avg:.1f} rows per match key, so summarize it per {label} first "
        "to avoid repeated rows.",
    )


def suggest(left_df: pd.DataFrame, right_df: pd.DataFrame, left_types: Types = None,
            right_types: Types = None) -> tuple[list[Suggestion], SummarizeHint | None]:
    """Ranked match-key suggestions (best first) and, when one side repeats its keys, a summarize-first hint.
    ``left_types``/``right_types`` are the catalog's column types (column -> ``number|text|date|bool``)."""
    lcols, rcols = _candidates(left_df, left_types), _candidates(right_df, right_types)
    lgrains = {c.name: _grain(c) for c in lcols}
    rgrains = {c.name: _grain(c) for c in rcols}
    out = [
        s
        for lc in lcols
        for rc in rcols
        if (s := _score_pair(lc, rc, lgrains[lc.name], rgrains[rc.name])) is not None and s.score >= MIN_SCORE
    ]
    out.sort(key=lambda s: (-s.score, -s.overlap, s.left, s.right))
    return out, _hint(_pick_keys(out, left_df, right_df), left_df, right_df, left_types, right_types)

"""Funnel analysis: how many entities reach each step, where they drop off, and which segments convert better.

Two input shapes:
- an event log, with one row per (entity, step) and ``step_col`` naming the step; with ``time_col``, a step only
  counts when it happens at or after the entity's previous step (a strict, ordered funnel);
- one row per entity with one column per step (true/1 when reached); give ``steps`` as those column names.

An entity reaches step k only if it reached every earlier step. With ``segment_col``, each step's conversion is
compared across segments with a chi-square test, and the step with the largest gap between segments is named.
"""

from __future__ import annotations

import pandas as pd
from pydantic import BaseModel
from scipy import stats
from statsmodels.stats.proportion import proportion_confint

MAX_STEPS = 12
MAX_SEGMENTS = 20


class FunnelStep(BaseModel):
    step: str
    entities: int
    conversion_from_previous: float | None  # share of the previous step's entities that reached this one
    conversion_from_start: float
    ci_from_previous: tuple[float, float] | None = None
    drop_off: int  # entities lost since the previous step


class SegmentFunnel(BaseModel):
    segment: str
    entities: list[int]
    conversion_from_start: list[float]
    conversion_from_previous: list[float | None]


class StepComparison(BaseModel):
    step: str
    p_value: float
    best_segment: str
    best_rate: float
    worst_segment: str
    worst_rate: float


class FunnelResult(BaseModel):
    steps: list[FunnelStep]
    overall_conversion: float
    biggest_drop: str | None
    segment_col: str | None = None
    segments: list[SegmentFunnel] = []
    step_tests: list[StepComparison] = []
    warnings: list[str] = []
    interpretation: str = ""


def _truthy(s: pd.Series) -> pd.Series:
    if pd.api.types.is_bool_dtype(s):
        return s.fillna(False).astype(bool)
    if pd.api.types.is_numeric_dtype(s):
        return s.fillna(0) > 0
    low = s.astype(str).str.strip().str.lower()
    return low.isin(["true", "yes", "y", "1", "t"])


def _reached_from_log(df: pd.DataFrame, entity_col: str, step_col: str, steps: list[str],
                      time_col: str | None) -> pd.DataFrame:
    """Entity x step boolean frame: reached this step (after the previous one, when times are given)."""
    log = df[[entity_col, step_col] + ([time_col] if time_col else [])].dropna(subset=[entity_col, step_col]).copy()
    log[step_col] = log[step_col].astype(str)
    present = set(log[step_col].unique())
    absent = [s for s in steps if s not in present]
    if absent:
        some = sorted(present)[:15]
        raise ValueError(f"Step(s) {absent} never appear in '{step_col}'. Values include: {some}.")
    entities = pd.Index(log[entity_col].unique())
    reached = pd.DataFrame(False, index=entities, columns=steps)
    if not time_col:
        for s in steps:
            reached[s] = entities.isin(log.loc[log[step_col] == s, entity_col].unique())
        return reached.cumprod(axis=1).astype(bool)
    log[time_col] = pd.to_datetime(log[time_col], errors="coerce", utc=True).dt.tz_convert(None)
    log = log.dropna(subset=[time_col])
    prev_time = None  # entity -> time the previous step was first reached (in order)
    for s in steps:
        ev = log.loc[log[step_col] == s, [entity_col, time_col]]
        if prev_time is not None:
            ev = ev.merge(prev_time.rename("prev").reset_index(), on=entity_col)
            ev = ev[ev[time_col] >= ev["prev"]]
        first = ev.groupby(entity_col)[time_col].min()
        reached[s] = entities.isin(first.index)
        prev_time = first
    return reached


def funnel(
    df: pd.DataFrame,
    steps: list[str],
    entity_col: str | None = None,
    step_col: str | None = None,
    time_col: str | None = None,
    segment_col: str | None = None,
) -> FunnelResult:
    steps = [str(s) for s in dict.fromkeys(steps)]
    if not 2 <= len(steps) <= MAX_STEPS:
        raise ValueError(f"A funnel needs 2 to {MAX_STEPS} steps, in order.")
    warns: list[str] = []
    if step_col:
        if not entity_col:
            raise ValueError("An event-log funnel needs entity_col (the user, session or order id).")
        for c in [entity_col, step_col] + ([time_col] if time_col else []):
            if c not in df.columns:
                raise ValueError(f"Column '{c}' not found.")
        reached = _reached_from_log(df, entity_col, step_col, steps, time_col)
        seg = None
        if segment_col:
            if segment_col not in df.columns:
                raise ValueError(f"Column '{segment_col}' not found.")
            first = df.dropna(subset=[entity_col]).groupby(entity_col)[segment_col].first()
            seg = first.reindex(reached.index).astype("string").fillna("(missing)")
            if df.groupby(entity_col)[segment_col].nunique().gt(1).any():
                warns.append(f"Some entities have several values of {segment_col}; each uses its first.")
    else:
        missing = [s for s in steps if s not in df.columns]
        if missing:
            raise ValueError(f"Step column(s) not found: {missing}. For an event log, pass step_col and entity_col.")
        for c in [entity_col, segment_col]:
            if c and c not in df.columns:
                raise ValueError(f"Column '{c}' not found.")
        flags = pd.DataFrame({s: _truthy(df[s]).to_numpy() for s in steps}, index=df.index)
        if entity_col:
            # An entity with several rows reached a step if any of its rows did.
            reached = flags.groupby(df[entity_col]).any()
            seg_src = df.dropna(subset=[segment_col]).groupby(entity_col)[segment_col].first() if segment_col else None
        else:
            reached = flags
            seg_src = df[segment_col] if segment_col else None
        jumps = int((reached.astype(int).diff(axis=1).fillna(0) > 0).any(axis=1).sum())
        if jumps:
            warns.append(f"{jumps:,} rows reach a later step without an earlier one; they count only up to the first "
                         "step they missed.")
        reached = reached.cumprod(axis=1).astype(bool)
        seg = (seg_src.reindex(reached.index).astype("string").fillna("(missing)") if seg_src is not None
               else None)

    counts = reached.sum().astype(int)
    start = int(counts.iloc[0])
    if start == 0:
        raise ValueError(f"No entity reached the first step '{steps[0]}'.")
    out_steps = []
    for i, s in enumerate(steps):
        n = int(counts[s])
        prev = int(counts.iloc[i - 1]) if i else None
        ci = None
        if prev:
            lo, hi = proportion_confint(n, prev, method="wilson")
            ci = (float(lo), float(hi))
        out_steps.append(FunnelStep(
            step=s, entities=n, conversion_from_previous=None if prev is None else (n / prev if prev else 0.0),
            conversion_from_start=n / start, ci_from_previous=ci, drop_off=0 if prev is None else prev - n,
        ))
    rates = [(st.step, st.conversion_from_previous) for i, st in enumerate(out_steps[1:], 1)
             if st.conversion_from_previous is not None and out_steps[i - 1].entities > 0]
    biggest = min(rates, key=lambda x: x[1])[0] if rates else None

    seg_out: list[SegmentFunnel] = []
    tests: list[StepComparison] = []
    if seg is not None:
        levels = seg.value_counts()
        if len(levels) > MAX_SEGMENTS:
            raise ValueError(f"'{segment_col}' has {len(levels)} segments (limit {MAX_SEGMENTS}).")
        seg = seg.to_numpy()
        for lv in levels.index:
            r = reached[seg == lv]
            c = r.sum().astype(int).tolist()
            seg_out.append(SegmentFunnel(
                segment=str(lv), entities=c, conversion_from_start=[x / c[0] if c[0] else 0.0 for x in c],
                conversion_from_previous=[None] + [c[i] / c[i - 1] if c[i - 1] else None for i in range(1, len(c))],
            ))
        for i in range(1, len(steps)):
            prev_mask = reached.iloc[:, i - 1].to_numpy()
            table = pd.crosstab(seg[prev_mask], reached.iloc[:, i].to_numpy()[prev_mask])
            if table.shape[0] < 2 or table.shape[1] < 2:
                continue
            p = float(stats.chi2_contingency(table)[1])
            rate = {s.segment: s.conversion_from_previous[i] for s in seg_out
                    if s.conversion_from_previous[i] is not None and s.entities[i - 1] >= 20}
            if len(rate) < 2:
                continue
            best, worst = max(rate, key=rate.get), min(rate, key=rate.get)
            tests.append(StepComparison(step=steps[i], p_value=p, best_segment=best, best_rate=rate[best],
                                        worst_segment=worst, worst_rate=rate[worst]))
        if len(steps) > 2 and tests:
            from adsci.analytics.stats import holm_adjust

            for t, pa in zip(tests, holm_adjust([t.p_value for t in tests]), strict=True):
                t.p_value = float(pa)

    overall = out_steps[-1].conversion_from_start
    parts = [f"{start:,} entities started at '{steps[0]}'; {out_steps[-1].entities:,} reached '{steps[-1]}' "
             f"({overall:.1%} overall)."]
    if biggest:
        b = next(s for s in out_steps if s.step == biggest)
        parts.append(f"The weakest step is '{biggest}': {b.conversion_from_previous:.1%} of those at the previous "
                     f"step continue ({b.drop_off:,} lost).")
    sig = sorted((t for t in tests if t.p_value < 0.05), key=lambda t: t.worst_rate - t.best_rate)
    if sig:
        t = sig[0]
        parts.append(f"By {segment_col}, the widest significant gap is at '{t.step}': {t.best_segment} converts "
                     f"{t.best_rate:.1%} vs {t.worst_segment} {t.worst_rate:.1%} (p = {t.p_value:.3g}, Holm-adjusted "
                     "across steps).")
    elif seg is not None:
        parts.append(f"No step's conversion differs significantly by {segment_col}.")
    parts.append("Segment differences are associations, not proof that the segment causes them.")
    return FunnelResult(
        steps=out_steps, overall_conversion=overall, biggest_drop=biggest, segment_col=segment_col,
        segments=seg_out, step_tests=tests, warnings=warns, interpretation=" ".join(parts),
    )


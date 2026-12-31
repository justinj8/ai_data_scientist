"""The automatic dataset overview shown on the dashboard."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from adsci.analytics.profile import profile_frame
from adsci.kernel.plotly_json import figure_to_plain
from adsci.tools.base import ChartBlock, Metric, frame_to_table

MAX_DISTRIBUTIONS = 8
PREVIEW_ROWS = 200
HIST_BINS = 40


def _bins(values: np.ndarray) -> tuple[float, float, float]:
    """Start, end and width of up to ``HIST_BINS`` round-numbered bins over ``values`` (Plotly's own choice of
    1, 2, 2.5 or 5 times a power of ten; whole numbers keep bins at least 1 wide, so each value has its own)."""
    lo, hi = float(values.min()), float(values.max())
    raw = (hi - lo) / HIST_BINS or 1.0
    power = 10.0 ** math.floor(math.log10(raw))
    size = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    whole = bool(np.all(np.mod(values, 1) == 0))
    if whole:
        size = max(size, 1.0)
    start = math.floor(lo / size) * size - (0.5 if whole else 0)  # whole numbers sit inside a bin, not on an edge
    end = start + size * (math.floor((hi - start) / size) + 1)
    return round(start, 12), round(end, 12), round(size, 12)


def _histogram(series: pd.Series, name: str):
    """A histogram counted here rather than in the browser: Plotly would otherwise be sent every value (four
    numeric columns of a 50,000-row sample came to over a megabyte) and bin them on the main thread."""
    import plotly.graph_objects as go

    values = pd.to_numeric(series, errors="coerce").to_numpy(dtype="float64", na_value=np.nan)
    values = values[np.isfinite(values)]
    if not len(values):
        return go.Figure(layout={"title": name})
    start, end, size = _bins(values)
    counts, edges = np.histogram(values, bins=np.linspace(start, end, round((end - start) / size) + 1))
    keep = counts > 0
    centers = np.round((edges[:-1] + edges[1:]) / 2, 12)[keep]
    # A histogram trace that sums the given counts into the same bins draws exactly as if it had binned the
    # values itself, and keeps Plotly's bin-range hover labels and the app's histogram styling.
    trace = go.Histogram(x=centers.tolist(), y=counts[keep].tolist(), histfunc="sum",
                         xbins={"start": start, "end": end, "size": size},
                         hovertemplate=f"{name}=%{{x}}<br>count=%{{y}}<extra></extra>")
    return go.Figure(trace, layout={"title": name})


def build_overview(df: pd.DataFrame) -> dict:
    import plotly.express as px  # here, not at module level: plotly is slow to import and startup must not wait

    p = profile_frame(df)
    missing = float(df.isna().mean().mean() * 100) if len(df) else 0.0
    metrics = [
        Metric(label="Rows", value=f"{p.n_rows:,}"),
        Metric(label="Columns", value=str(p.n_cols)),
        Metric(label="Missing cells", value=f"{missing:.1f}%"),
        Metric(label="Duplicate rows", value=f"{p.duplicate_rows:,}"),
    ]
    dates = [c.name for c in p.columns if c.semantic == "datetime"]
    if dates:
        d = pd.to_datetime(df[dates[0]], errors="coerce").dropna()
        if len(d):
            metrics.append(Metric(label="Date range", value=f"{d.min():%Y-%m-%d} → {d.max():%Y-%m-%d}", detail=dates[0]))
    charts: list[ChartBlock] = []
    for c in p.columns:
        if len(charts) >= MAX_DISTRIBUTIONS:
            break
        if c.semantic == "numeric":
            fig = _histogram(df[c.name], c.name)
        elif c.semantic in ("categorical", "boolean") and c.top_values:
            top = pd.DataFrame(c.top_values)
            top["value"] = top["value"].astype(str)
            fig = px.bar(top, x="value", y="count", title=c.name)
        elif c.semantic == "datetime":
            s = pd.to_datetime(df[c.name], errors="coerce").dropna().dt.to_period("M").dt.to_timestamp()
            counts = s.value_counts().sort_index().rename_axis("month").reset_index(name="rows")
            fig = px.line(counts, x="month", y="rows", title=f"{c.name} (rows per month)")
        else:
            continue
        fig.update_layout(showlegend=False, margin={"r": 10, "t": 40, "b": 30}, height=260)
        # The title names the column; axis titles of "value", "count" or the column again only crowd a small chart.
        fig.update_xaxes(title=None)
        fig.update_yaxes(title=None)
        charts.append(ChartBlock(figure=figure_to_plain(fig), title=c.name))
    correlation = None
    if p.correlations:
        names = list(p.correlations)
        z = [[p.correlations[a][b] for b in names] for a in names]
        fig = px.imshow(z, x=names, y=names, zmin=-1, zmax=1, color_continuous_scale="RdBu_r", text_auto=".2f",
                        title="Correlations")
        correlation = ChartBlock(figure=figure_to_plain(fig), title="Correlations")
    # The first rows as JSON-safe values (ISO dates, null for NaN/NaT), for the inspector's preview table.
    preview = frame_to_table(df, max_rows=PREVIEW_ROWS)
    return {
        "metrics": [m.model_dump() for m in metrics],
        "warnings": [w.model_dump() for w in p.warnings],
        "distributions": [c.model_dump() for c in charts],
        "correlation": correlation.model_dump() if correlation else None,
        "columns": [c.model_dump(include={"name", "semantic", "missing_pct", "n_unique"}) for c in p.columns],
        "preview": {"columns": preview.columns, "rows": preview.rows},
    }

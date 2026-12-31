"""Agent tools for causal effects from observational data: difference in differences, propensity weighting and
interrupted time series. Each reports the check its key assumption needs, and the assumption itself."""

from __future__ import annotations

import asyncio
from typing import Literal

import plotly.graph_objects as go
from pydantic import BaseModel, Field

from adsci.analytics.causal import diff_in_diff, interrupted_time_series, propensity_weighting
from adsci.data.base import DataRef
from adsci.kernel.plotly_json import figure_to_plain
from adsci.tools.advanced_tools import _call, _notes, _out, _p
from adsci.tools.base import ChartBlock, Metric, MetricsBlock, TableBlock, Tool, ToolContext, ToolOutput


def _g(v: float | None) -> str:
    if v is None:
        return "n/a"
    return f"{v:,.0f}" if abs(v) >= 10_000 else f"{v:.4g}"


def _ci(lo: float, hi: float) -> str:
    return f"{_g(lo)} to {_g(hi)}"


# ---------------------------------------------------------------- difference in differences


class DiDInput(BaseModel):
    data: DataRef
    outcome: str = Field(description="Numeric outcome column (sales, a 0/1 conversion flag...).")
    group_col: str = Field(description="Column that marks the treated group versus the comparison group.")
    treated_value: str | None = Field(None, description="Value of group_col for the treated group (not needed when "
                                      "group_col is 0/1).")
    time_col: str = Field(description="Date or period column.")
    post_start: str = Field(description="First date (or period value) after the change, e.g. '2024-07-01'.")
    unit_col: str | None = Field(None, description="Column identifying the unit observed repeatedly (store, "
                                 "customer); gives clustered errors. Strongly recommended for panel data.")
    covariates: list[str] | None = Field(None, description="Optional controls.")


class DiDTool(Tool):
    name = "diff_in_diff"
    description = (
        "Causal effect of a change that reached one group and not another (a launch in some regions, a price change "
        "for some stores): difference in differences with clustered or robust errors, the 2x2 table of means, the "
        "gap per period, and a parallel-trends check on the pre-period."
    )
    Input = DiDInput

    async def run(self, args: DiDInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(diff_in_diff, df, args.outcome, args.group_col, args.time_col, args.post_start,
                                    args.treated_value, args.covariates, args.unit_col)
        call = _call("diff_in_diff", outcome=args.outcome, group_col=args.group_col, time_col=args.time_col,
                     post_start=args.post_start, treated_value=args.treated_value, covariates=args.covariates,
                     unit_col=args.unit_col)
        pt = ("n/a" if r.pretrend_p is None else _p(r.pretrend_p))
        ui: list = [MetricsBlock(items=[
            Metric(label="Effect", value=_g(r.effect), detail=f"95% CI {_ci(r.ci_low, r.ci_high)}"),
            Metric(label="Relative", value="n/a" if r.rel_effect is None else f"{r.rel_effect:+.1%}",
                   detail="vs. no change"),
            Metric(label="p-value", value=_p(r.p_value), detail=r.se_kind),
            Metric(label="Parallel trends", value=pt,
                   detail="pre-trend test" if r.pretrend_p is None or r.pretrend_p >= 0.05 else "doubtful"),
        ])]
        if r.periods:
            pre = [p for p in r.periods if not p.post]
            post = [p for p in r.periods if p.post]
            fig = go.Figure()
            for name, ps in (("before", pre), ("after", post)):
                if ps:
                    fig.add_trace(go.Scatter(
                        x=[p.period for p in ps], y=[p.gap for p in ps], mode="markers+lines", name=name,
                        error_y=dict(type="data", symmetric=False,
                                     array=[(p.ci_high - p.gap) if p.ci_high is not None else 0 for p in ps],
                                     arrayminus=[(p.gap - p.ci_low) if p.ci_low is not None else 0 for p in ps])))
            fig.add_hline(y=0, line_dash="dot")
            title = f"Treated minus comparison {r.outcome}, per period"
            fig.update_layout(title=title, yaxis_title=f"gap in {r.outcome}")
            ui.append(ChartBlock(figure=figure_to_plain(fig), title=title))
        ui.append(TableBlock(columns=["group", "period", "mean", "rows"],
                             rows=[[c.group, c.period, round(c.mean, 5), c.n] for c in r.cells], total_rows=4))
        ui.append(_notes(r.interpretation, r.warnings + warns))
        lines = [r.interpretation,
                 f"effect={r.effect:.6g} CI=[{r.ci_low:.6g}, {r.ci_high:.6g}] p={r.p_value:.4g} se={r.se_kind} "
                 f"rel_effect={'n/a' if r.rel_effect is None else f'{r.rel_effect:.4g}'} n={r.n}",
                 f"pre-trend test p={'n/a' if r.pretrend_p is None else f'{r.pretrend_p:.4g}'} "
                 f"(pre periods: {r.pre_periods})"]
        lines += [f"{c.group} {c.period}: mean={c.mean:.6g} n={c.n}" for c in r.cells]
        lines += [f"gap {p.period}{' (after)' if p.post else ''}: {p.gap:.6g}" for p in r.periods[-24:]]
        lines += [f"WARNING: {w}" for w in r.warnings + warns]
        return _out(ctx, args.data, call, lines, ui, r)


# ---------------------------------------------------------------- propensity weighting


class PropensityInput(BaseModel):
    data: DataRef
    outcome: str = Field(description="Numeric or 0/1 outcome column.")
    treatment: str = Field(description="Column marking who was treated (0/1, or two values with treated_value).")
    treated_value: str | None = Field(None, description="Value of the treatment column that means treated.")
    covariates: list[str] = Field(min_length=1, description="Everything measured before treatment that influenced "
                                  "both who was treated and the outcome (confounders). Never include things the "
                                  "treatment itself changed.")
    estimand: Literal["ate", "att"] = Field("ate", description="ate: effect on everyone; att: effect on those who "
                                            "were treated.")


class PropensityTool(Tool):
    name = "propensity_weighting"
    description = (
        "Causal effect of a treatment that wasn't randomized (a feature some customers adopted, a programme some "
        "joined), adjusting for confounders: propensity scores, inverse propensity weighting and a doubly robust "
        "(AIPW) estimate with a CI, plus overlap, covariate balance (SMD) before and after weighting, and effective "
        "sample sizes."
    )
    Input = PropensityInput

    async def run(self, args: PropensityInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(propensity_weighting, df, args.outcome, args.treatment, args.covariates,
                                    args.treated_value, args.estimand)
        call = _call("propensity_weighting", outcome=args.outcome, treatment=args.treatment,
                     covariates=args.covariates, treated_value=args.treated_value, estimand=args.estimand)
        worst = max((abs(b.smd_after) for b in r.balance), default=0.0)
        ui: list = [MetricsBlock(items=[
            Metric(label=f"Effect ({r.estimand.upper()})", value=_g(r.effect), detail=f"95% CI {_ci(r.ci_low, r.ci_high)}"),
            Metric(label="Raw difference", value=_g(r.naive_diff), detail=f"weighting alone {_g(r.ipw_effect)}"),
            Metric(label="p-value", value=_p(r.p_value), detail="doubly robust"),
            Metric(label="Worst balance after", value=f"{worst:.2f}", detail="|SMD|, aim < 0.1"),
        ])]
        fig = go.Figure()
        for group, pts in r.propensity_hist.items():
            fig.add_trace(go.Bar(x=[p[0] for p in pts], y=[p[1] for p in pts], name=group, opacity=0.7))
        title = "Overlap: propensity scores by group"
        fig.update_layout(title=title, barmode="overlay", xaxis_title="propensity to be treated",
                          yaxis_title="share of group")
        ui.append(ChartBlock(figure=figure_to_plain(fig), title=title))
        shown = r.balance[:15][::-1]
        bal = go.Figure()
        bal.add_trace(go.Scatter(x=[abs(b.smd_before) for b in shown], y=[b.covariate for b in shown],
                                 mode="markers", name="before weighting"))
        bal.add_trace(go.Scatter(x=[abs(b.smd_after) for b in shown], y=[b.covariate for b in shown],
                                 mode="markers", name="after weighting"))
        bal.add_vline(x=0.1, line_dash="dash")
        btitle = "Covariate balance (|standardized mean difference|)"
        bal.update_layout(title=btitle, xaxis_title="|SMD|")
        ui.append(ChartBlock(figure=figure_to_plain(bal), title=btitle))
        ui.append(TableBlock(columns=["covariate", "SMD before", "SMD after"],
                             rows=[[b.covariate, round(b.smd_before, 4), round(b.smd_after, 4)] for b in r.balance],
                             total_rows=len(r.balance)))
        ui.append(_notes(r.interpretation, r.warnings + warns))
        lines = [r.interpretation,
                 f"estimand={r.estimand} aipw_effect={r.effect:.6g} CI=[{r.ci_low:.6g}, {r.ci_high:.6g}] "
                 f"p={r.p_value:.4g} ipw_effect={r.ipw_effect:.6g} naive_diff={r.naive_diff:.6g} "
                 f"rel_effect={'n/a' if r.rel_effect is None else f'{r.rel_effect:.4g}'}",
                 f"treated_mean={r.treated_mean:.6g} counterfactual_mean={r.control_mean:.6g} n={r.n} "
                 f"n_treated={r.n_treated} trimmed={r.n_trimmed} ess_treated={r.ess_treated:.0f} "
                 f"ess_control={r.ess_control:.0f}"]
        lines += [f"balance {b.covariate}: SMD before={b.smd_before:.3f} after={b.smd_after:.3f}" for b in r.balance[:20]]
        lines += [f"WARNING: {w}" for w in r.warnings + warns]
        return _out(ctx, args.data, call, lines, ui, r)


# ---------------------------------------------------------------- interrupted time series


class ITSInput(BaseModel):
    data: DataRef
    date_col: str
    value_col: str
    intervention: str = Field(description="Date the change took effect, e.g. '2024-07-01'.")
    agg: Literal["sum", "mean"] | None = Field(None, description="How rows combine per period: sum for totals, mean "
                                               "for rates. Default: chosen from the column.")
    freq: str | None = Field(None, description="Optional period: D, W, MS (month), QS. Default: inferred.")


class ITSTool(Tool):
    name = "interrupted_time_series"
    description = (
        "Causal effect of an intervention on one series when there is no comparison group (a site redesign, a "
        "policy start date): segmented regression with the pre-period trend and seasonality, Newey-West errors, "
        "level and slope change, the cumulative effect against the counterfactual, and a placebo check."
    )
    Input = ITSInput

    async def run(self, args: ITSInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(interrupted_time_series, df, args.date_col, args.value_col, args.intervention,
                                    args.agg, args.freq)
        call = _call("interrupted_time_series", date_col=args.date_col, value_col=args.value_col,
                     intervention=args.intervention, agg=args.agg, freq=args.freq)
        ui: list = [MetricsBlock(items=[
            Metric(label="Level change", value=_g(r.level_change), detail=f"p {_p(r.level_p)}"),
            Metric(label="Trend change", value=_g(r.slope_change), detail=f"per period, p {_p(r.slope_p)}"),
            Metric(label="Cumulative effect", value=_g(r.cumulative_effect),
                   detail=f"95% CI {_ci(*r.cumulative_ci)}"),
            Metric(label="Placebo check", value="n/a" if r.placebo_p is None else _p(r.placebo_p),
                   detail="should be > 0.05"),
        ])]
        x = [s[0] for s in r.series]
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=x, y=[s[1] for s in r.series], mode="lines", name="actual", opacity=0.6))
        fig.add_trace(go.Scatter(x=x, y=[s[2] for s in r.series], mode="lines", name="model"))
        fig.add_trace(go.Scatter(x=x, y=[s[3] for s in r.series], mode="lines", name="without the change",
                                 line_dash="dash"))
        fig.add_vline(x=r.intervention, line_dash="dot")
        title = f"{r.value_col}: before and after {r.intervention}"
        fig.update_layout(title=title, yaxis_title=f"{r.value_col} ({r.agg})")
        ui.append(ChartBlock(figure=figure_to_plain(fig), title=title))
        ui.append(_notes(r.interpretation, r.warnings + warns))
        lines = [r.interpretation,
                 f"freq={r.freq} agg={r.agg} pre_periods={r.pre_periods} post_periods={r.post_periods} "
                 f"seasonal={r.seasonal}",
                 f"level_change={r.level_change:.6g} CI=[{r.level_ci[0]:.6g}, {r.level_ci[1]:.6g}] p={r.level_p:.4g}",
                 f"slope_change={r.slope_change:.6g} CI=[{r.slope_ci[0]:.6g}, {r.slope_ci[1]:.6g}] p={r.slope_p:.4g}",
                 f"cumulative_effect={r.cumulative_effect:.6g} CI=[{r.cumulative_ci[0]:.6g}, {r.cumulative_ci[1]:.6g}] "
                 f"avg_effect_per_period={r.avg_effect:.6g} "
                 f"rel_effect={'n/a' if r.rel_effect is None else f'{r.rel_effect:.4g}'}",
                 f"placebo_level_p={'n/a' if r.placebo_p is None else f'{r.placebo_p:.4g}'}"]
        lines += [f"WARNING: {w}" for w in r.warnings + warns]
        out: ToolOutput = _out(ctx, args.data, call, lines, ui, r)
        if out.data is not None:
            out.data.pop("series", None)  # thousands of points: evidence enough in the summary
        return out

"""Agent tools for survival, funnels, customer value, concentration, change points, bootstrap CIs and experiment
planning."""

from __future__ import annotations

import asyncio
from typing import Literal

import plotly.graph_objects as go
from pydantic import BaseModel, Field, model_validator

from adsci.analytics.changepoints import detect_changepoints
from adsci.analytics.customers import concentration, rfm_analysis
from adsci.analytics.funnel import funnel
from adsci.analytics.resampling import bootstrap_ci, plan_experiment
from adsci.analytics.survival import survival_analysis
from adsci.data.base import DataRef
from adsci.kernel.plotly_json import figure_to_plain
from adsci.tools.analytic_base import record
from adsci.tools.base import (
    ChartBlock,
    Metric,
    MetricsBlock,
    TableBlock,
    TextBlock,
    Tool,
    ToolContext,
    ToolOutput,
)


def _p(p: float | None) -> str:
    return "n/a" if p is None else ("< 0.001" if p < 0.001 else f"{p:.4f}")


def _notes(interp: str, warns: list[str]) -> TextBlock:
    return TextBlock(format="markdown", text=interp + ("\n\n" + "\n".join(f"- ⚠ {w}" for w in warns) if warns else ""))


def _call(fn: str, **kw) -> str:
    args = ", ".join(f"{k}={v!r}" for k, v in kw.items() if v is not None)
    return f"{fn}(df, {args})"


def _out(ctx: ToolContext, data: DataRef, call: str, lines: list[str], ui: list, result) -> ToolOutput:
    return ToolOutput(summary="\n".join(lines)[: ctx.settings.model_summary_chars], ui=ui,
                      code=record(ctx, data, call), language="python", data=result.model_dump())


# ---------------------------------------------------------------- survival


class SurvivalInput(BaseModel):
    data: DataRef
    duration_col: str = Field(description="Time each row was observed: until the event, or until now if it hasn't "
                              "happened (e.g. tenure_months). Compute it in SQL from dates if needed.")
    event_col: str = Field(description="1 if the event (churn, failure...) happened, 0 if still waiting (censored).")
    group_col: str | None = Field(None, description="Optional column to compare curves across (log-rank test).")
    covariates: list[str] | None = Field(None, description="Optional columns for a Cox model (hazard ratios).")


class SurvivalTool(Tool):
    name = "survival_analysis"
    description = (
        "Time-to-event analysis (time to churn, to failure, to first purchase) that counts rows still waiting as "
        "censored instead of ignoring them: Kaplan-Meier curves with CIs and median time, a log-rank test across "
        "groups, and an optional Cox model with hazard ratios and a proportional-hazards check."
    )
    Input = SurvivalInput

    async def run(self, args: SurvivalInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(survival_analysis, df, args.duration_col, args.event_col, args.group_col,
                                    args.covariates)
        items = [Metric(label="Rows", value=f"{r.n:,}", detail=f"{r.events:,} events"),
                 Metric(label="Censored", value=f"{1 - r.events / r.n:.0%}", detail="still waiting")]
        if len(r.curves) == 1:
            c = r.curves[0]
            items.append(Metric(label="Median time", value="not reached" if c.median is None else f"{c.median:g}"))
        if r.logrank_p is not None:
            items.append(Metric(label="Log-rank p", value=_p(r.logrank_p),
                                detail="curves differ" if r.logrank_p < 0.05 else "no clear difference"))
        ui: list = [MetricsBlock(items=items)]
        fig = go.Figure()
        for c in r.curves:
            name = c.group if c.group != "all" else "all rows"
            fig.add_trace(go.Scatter(x=c.times, y=c.survival, mode="lines", line_shape="hv", name=name))
        for c in r.curves:
            name = c.group if c.group != "all" else "all rows"
            if len(r.curves) <= 4:
                fig.add_trace(go.Scatter(x=c.times, y=c.ci_low, mode="lines", line_shape="hv", line_width=0,
                                         showlegend=False, hoverinfo="skip", name=f"{name} CI low"))
                fig.add_trace(go.Scatter(x=c.times, y=c.ci_high, mode="lines", line_shape="hv", line_width=0,
                                         fill="tonexty", opacity=0.15, showlegend=False, hoverinfo="skip",
                                         name=f"{name} 95% CI"))
        title = f"Share without the event over {r.duration_col}"
        fig.update_layout(title=title, xaxis_title=r.duration_col, yaxis_title="survival probability",
                          yaxis_range=[0, 1.02])
        ui.append(ChartBlock(figure=figure_to_plain(fig), title=title))
        refs = list(r.curves[0].survival_at)
        ui.append(TableBlock(
            columns=["group", "n", "events", "median", "median CI"] + [f"S({t})" for t in refs],
            rows=[[c.group, c.n, c.events, c.median, f"{c.median_ci[0]} to {c.median_ci[1]}"]
                  + [round(c.survival_at[t], 4) for t in refs] for c in r.curves],
            total_rows=len(r.curves),
        ))
        if r.cox:
            ui.append(TableBlock(
                columns=["term", "hazard ratio", "ci_low", "ci_high", "p_value", "PH check p"],
                rows=[[h.term + (" (unstable)" if h.unstable else ""), round(h.hazard_ratio, 4),
                       None if h.ci_low is None else round(h.ci_low, 4),
                       None if h.ci_high is None else round(h.ci_high, 4), round(h.p_value, 6),
                       None if h.ph_p_value is None else round(h.ph_p_value, 4)] for h in r.cox],
                total_rows=len(r.cox),
            ))
        ui.append(_notes(r.interpretation, r.warnings + warns))
        lines = [r.interpretation]
        for c in r.curves:
            at = ", ".join(f"S({t})={v:.4f}" for t, v in c.survival_at.items())
            lines.append(f"{c.group}: n={c.n} events={c.events} median={c.median} median_CI={c.median_ci} {at}")
        if r.logrank_p is not None:
            lines.append(f"log-rank chi2={r.logrank_chi2:.4g} p={r.logrank_p:.4g}")
        lines += [f"Cox {h.term}: UNSTABLE (separation), no valid CI" if h.unstable else
                  f"Cox {h.term}: HR={h.hazard_ratio:.4g} CI=[{h.ci_low:.4g}, {h.ci_high:.4g}] p={h.p_value:.4g} "
                  f"PH_p={h.ph_p_value}" for h in r.cox]
        lines += [f"WARNING: {w}" for w in r.warnings + warns]
        call = _call("survival_analysis", duration_col=args.duration_col, event_col=args.event_col,
                     group_col=args.group_col, covariates=args.covariates)
        return _out(ctx, args.data, call, lines, ui, r)


# ---------------------------------------------------------------- funnel


class FunnelInput(BaseModel):
    data: DataRef
    steps: list[str] = Field(min_length=2, max_length=12, description="Funnel steps in order: step names (event "
                             "log) or 0/1 column names (one row per entity).")
    entity_col: str | None = Field(None, description="User/session id. Required for an event log.")
    step_col: str | None = Field(None, description="Event-log column holding the step name. Omit when steps are columns.")
    time_col: str | None = Field(None, description="Event time; with it, steps must happen in order.")
    segment_col: str | None = Field(None, description="Optional column to compare conversion across.")


class FunnelTool(Tool):
    name = "funnel"
    description = (
        "Funnel analysis: entities reaching each step in order, step-to-step conversion with CIs, the weakest step, "
        "and (with segment_col) which segments convert better at each step, chi-square tested and Holm-adjusted. "
        "Accepts an event log (entity, step, optional time) or one row per entity with a 0/1 column per step."
    )
    Input = FunnelInput

    async def run(self, args: FunnelInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(funnel, df, args.steps, args.entity_col, args.step_col, args.time_col,
                                    args.segment_col)
        weakest = next((s for s in r.steps if s.step == r.biggest_drop), None)
        ui: list = [MetricsBlock(items=[
            Metric(label="Started", value=f"{r.steps[0].entities:,}", detail=r.steps[0].step),
            Metric(label="Completed", value=f"{r.steps[-1].entities:,}", detail=r.steps[-1].step),
            Metric(label="Overall conversion", value=f"{r.overall_conversion:.1%}"),
            Metric(label="Weakest step", value=r.biggest_drop or "n/a",
                   detail=None if weakest is None else f"{weakest.conversion_from_previous:.1%} continue"),
        ])]
        fig = go.Figure(go.Funnel(y=[s.step for s in r.steps], x=[s.entities for s in r.steps],
                                  textinfo="value+percent initial+percent previous"))
        fig.update_layout(title="Funnel")
        ui.append(ChartBlock(figure=figure_to_plain(fig), title="Funnel"))
        ui.append(TableBlock(
            columns=["step", "entities", "from previous", "CI low", "CI high", "from start", "lost"],
            rows=[[s.step, s.entities, None if s.conversion_from_previous is None else round(s.conversion_from_previous, 4),
                   None if s.ci_from_previous is None else round(s.ci_from_previous[0], 4),
                   None if s.ci_from_previous is None else round(s.ci_from_previous[1], 4),
                   round(s.conversion_from_start, 4), s.drop_off] for s in r.steps],
            total_rows=len(r.steps),
        ))
        if r.segments:
            ui.append(TableBlock(
                columns=[r.segment_col or "segment"] + [f"{s} (from start)" for s in args.steps],
                rows=[[g.segment] + [round(v, 4) for v in g.conversion_from_start] for g in r.segments],
                total_rows=len(r.segments),
            ))
        ui.append(_notes(r.interpretation, r.warnings + warns))
        lines = [r.interpretation]
        lines += [f"{s.step}: n={s.entities} from_prev={s.conversion_from_previous} CI={s.ci_from_previous} "
                  f"from_start={s.conversion_from_start:.4f} lost={s.drop_off}" for s in r.steps]
        lines += [f"segment {g.segment}: n={g.entities} from_start=" + ", ".join(f"{v:.4f}" for v in g.conversion_from_start)
                  for g in r.segments[:10]]
        lines += [f"step {t.step}: p_holm={t.p_value:.4g} best={t.best_segment} {t.best_rate:.4f} worst={t.worst_segment} "
                  f"{t.worst_rate:.4f}" for t in r.step_tests]
        lines += [f"WARNING: {w}" for w in r.warnings + warns]
        call = (f"funnel(df, steps={args.steps!r}"
                + "".join(f", {k}={v!r}" for k, v in (("entity_col", args.entity_col), ("step_col", args.step_col),
                                                     ("time_col", args.time_col), ("segment_col", args.segment_col)) if v)
                + ")")
        return _out(ctx, args.data, call, lines, ui, r)


# ---------------------------------------------------------------- customer value


class RFMInput(BaseModel):
    data: DataRef
    customer_col: str
    date_col: str = Field(description="Purchase date.")
    value_col: str = Field(description="Purchase amount.")
    as_of: str | None = Field(None, description="Reference date (YYYY-MM-DD); default the day after the last purchase.")


class RFMTool(Tool):
    name = "rfm_segments"
    description = (
        "RFM customer segmentation from purchase rows: scores recency, frequency and monetary value 1-5 by quintile "
        "and names segments (Champions, Loyal, At risk, Hibernating, Lost...) with each one's share of customers and "
        "revenue. Use it for customer-value, loyalty and win-back questions."
    )
    Input = RFMInput

    async def run(self, args: RFMInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(rfm_analysis, df, args.customer_col, args.date_col, args.value_col, args.as_of)
        champs = next((s for s in r.segments if s.segment == "Champions"), None)
        risk = next((s for s in r.segments if s.segment == "At risk"), None)
        ui: list = [MetricsBlock(items=[
            Metric(label="Customers", value=f"{r.customers:,}", detail=f"as of {r.as_of}"),
            Metric(label="Champions", value="0" if champs is None else f"{champs.share_of_customers:.0%}",
                   detail=None if champs is None else f"{champs.share_of_revenue:.0%} of revenue"),
            Metric(label="At risk", value="0" if risk is None else f"{risk.customers:,}",
                   detail=None if risk is None else f"{risk.share_of_revenue:.0%} of revenue"),
        ])]
        fig = go.Figure([
            go.Bar(name="share of customers", x=[s.segment for s in r.segments], y=[s.share_of_customers for s in r.segments]),
            go.Bar(name="share of revenue", x=[s.segment for s in r.segments], y=[s.share_of_revenue for s in r.segments]),
        ])
        fig.update_layout(title="RFM segments", barmode="group", yaxis_tickformat=".0%")
        ui.append(ChartBlock(figure=figure_to_plain(fig), title="RFM segments"))
        ui.append(TableBlock(
            columns=["segment", "customers", "share", "revenue", "revenue share", "avg recency (days)",
                     "avg purchases", "avg spend"],
            rows=[[s.segment, s.customers, round(s.share_of_customers, 4), round(s.revenue, 2),
                   round(s.share_of_revenue, 4), round(s.avg_recency_days, 1), round(s.avg_frequency, 2),
                   round(s.avg_monetary, 2)] for s in r.segments],
            total_rows=len(r.segments),
        ))
        ui.append(_notes(r.interpretation, r.warnings + warns))
        lines = [r.interpretation] + [
            f"{s.segment}: customers={s.customers} ({s.share_of_customers:.4f}) revenue={s.revenue:.6g} "
            f"({s.share_of_revenue:.4f}) recency={s.avg_recency_days:.4g}d freq={s.avg_frequency:.4g} "
            f"spend={s.avg_monetary:.6g}" for s in r.segments] + [f"WARNING: {w}" for w in r.warnings + warns]
        call = _call("rfm_analysis", customer_col=args.customer_col, date_col=args.date_col, value_col=args.value_col,
                     as_of=args.as_of)
        return _out(ctx, args.data, call, lines, ui, r)


class ConcentrationInput(BaseModel):
    data: DataRef
    value_col: str
    entity_col: str | None = Field(None, description="Sum value per entity first (e.g. customer, product).")


class ConcentrationTool(Tool):
    name = "concentration"
    description = (
        "How concentrated a value is across entities: share held by the top 1/10/20/50%, how many entities make up "
        "50% and 80% of the total, Gini coefficient, HHI and a Lorenz curve. Use it for Pareto / '80-20' and "
        "dependence-on-few-customers questions."
    )
    Input = ConcentrationInput

    async def run(self, args: ConcentrationInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(concentration, df, args.value_col, args.entity_col)
        ui: list = [MetricsBlock(items=[
            Metric(label="Top 20% share", value=f"{r.top_shares['top 20%']:.0%}"),
            Metric(label="Top 1% share", value=f"{r.top_shares['top 1%']:.0%}"),
            Metric(label="For 80% of total", value=f"{r.entities_for_80:,}", detail=f"of {r.entities:,}"),
            Metric(label="Gini", value=f"{r.gini:.2f}"),
        ])]
        fig = go.Figure([
            go.Scatter(x=[a for a, _ in r.lorenz], y=[b for _, b in r.lorenz], mode="lines", name="Lorenz curve"),
            go.Scatter(x=[0, 1], y=[0, 1], mode="lines", line_dash="dash", name="perfect equality"),
        ])
        fig.update_layout(title=f"Concentration of {r.value_col}", xaxis_title="share of entities (smallest first)",
                          yaxis_title=f"share of {r.value_col}", xaxis_tickformat=".0%", yaxis_tickformat=".0%")
        ui.append(ChartBlock(figure=figure_to_plain(fig), title=f"Concentration of {r.value_col}"))
        ui.append(_notes(r.interpretation, r.warnings + warns))
        lines = [r.interpretation, "top shares: " + ", ".join(f"{k}={v:.4f}" for k, v in r.top_shares.items()),
                 f"entities={r.entities} for_50%={r.entities_for_50} for_80%={r.entities_for_80} gini={r.gini:.4f} "
                 f"hhi={r.hhi:.4g} total={r.total:.6g}"] + [f"WARNING: {w}" for w in r.warnings + warns]
        call = _call("concentration", value_col=args.value_col, entity_col=args.entity_col)
        return _out(ctx, args.data, call, lines, ui, r)


# ---------------------------------------------------------------- change points


class ChangePointInput(BaseModel):
    data: DataRef
    date_col: str
    value_col: str
    min_segment: int | None = Field(None, ge=2, description="Shortest run of periods between changes.")


class ChangePointTool(Tool):
    name = "detect_changepoints"
    description = (
        "Find when a metric's level shifted for good (not one-day spikes; use detect_anomalies for those): buckets "
        "rows into a regular series, finds mean shifts by penalized binary segmentation, and reports each change "
        "date with before/after means, % change and a Welch test. Use it for 'when did this start dropping?'."
    )
    Input = ChangePointInput

    async def run(self, args: ChangePointInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(detect_changepoints, df, args.date_col, args.value_col, args.min_segment)
        last = r.changes[-1] if r.changes else None
        ui: list = [MetricsBlock(items=[
            Metric(label="Changes found", value=str(len(r.changes)), detail=f"{r.n_periods} {r.freq} periods"),
            Metric(label="Latest change", value=last.date if last else "none",
                   detail=None if last is None or last.rel_change is None else f"{last.rel_change:+.1%}"),
        ])]
        fig = go.Figure(go.Scatter(x=[d for d, _ in r.series], y=[v for _, v in r.series], mode="lines",
                                   name=args.value_col, opacity=0.6))
        for s in r.segments:
            fig.add_trace(go.Scatter(x=[s.start, s.end], y=[s.mean, s.mean], mode="lines", line_width=3,
                                     showlegend=False, name=f"mean {s.mean:.4g}"))
        for c in r.changes:
            fig.add_vline(x=c.date, line_dash="dot")
        title = f"{args.value_col}: level shifts"
        fig.update_layout(title=title, xaxis_title=args.date_col, yaxis_title=args.value_col)
        ui.append(ChartBlock(figure=figure_to_plain(fig), title=title))
        if r.changes:
            ui.append(TableBlock(
                columns=["from", "before", "after", "change", "% change", "p (descriptive)"],
                rows=[[c.date, round(c.before_mean, 4), round(c.after_mean, 4), round(c.change, 4),
                       None if c.rel_change is None else round(c.rel_change, 4), round(c.p_value, 6)] for c in r.changes],
                total_rows=len(r.changes),
            ))
        ui.append(_notes(r.interpretation, r.warnings + warns))
        lines = [r.interpretation] + [f"segment {s.start}..{s.end}: mean={s.mean:.6g} ({s.periods} periods)"
                                      for s in r.segments] + [f"WARNING: {w}" for w in r.warnings + warns]
        call = _call("detect_changepoints", date_col=args.date_col, value_col=args.value_col, min_segment=args.min_segment)
        return _out(ctx, args.data, call, lines, ui, r)


# ---------------------------------------------------------------- bootstrap


class BootstrapInput(BaseModel):
    data: DataRef
    column: str = Field(description="Numeric column (the numerator for a ratio).")
    statistic: Literal["mean", "median", "percentile", "trimmed_mean", "std", "ratio"] = "median"
    denominator: str | None = Field(None, description="For statistic=ratio: sum(column) / sum(denominator).")
    percentile: float = Field(90.0, gt=0, lt=100, description="For statistic=percentile.")
    group_col: str | None = Field(None, description="Compare two groups: the CI is for (second - first).")
    groups: list[str] | None = Field(None, min_length=2, max_length=2,
                                     description="The two levels of group_col, baseline first.")


class BootstrapTool(Tool):
    name = "bootstrap_ci"
    description = (
        "Bootstrap confidence interval (BCa) for statistics without a simple formula: median, a percentile, a "
        "trimmed mean, the standard deviation, or a ratio of sums such as revenue per visitor, for one group or as "
        "the difference between two groups. Use it for medians and ratio metrics instead of guessing an interval."
    )
    Input = BootstrapInput

    async def run(self, args: BootstrapInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(bootstrap_ci, df, args.column, args.statistic, args.group_col, args.groups,
                                    args.denominator, args.percentile)
        label = "Difference" if r.compared else r.statistic
        ui: list = [MetricsBlock(items=[
            Metric(label=label, value=f"{r.estimate:.4g}", detail=f"95% CI {r.ci_low:.4g} to {r.ci_high:.4g}"),
            Metric(label="Method", value=r.method, detail=f"{r.n_resamples:,} resamples"),
        ] + [Metric(label=f"{k}", value=f"{v:.4g}", detail=f"n={r.group_n[k]:,}") for k, v in r.groups.items()])]
        ui.append(_notes(r.interpretation, r.warnings + warns))
        lines = [r.interpretation, f"estimate={r.estimate:.6g} CI=[{r.ci_low:.6g}, {r.ci_high:.6g}] method={r.method}",
                 "groups: " + ", ".join(f"{k}={v:.6g} (n={r.group_n[k]})" for k, v in r.groups.items())]
        lines += [f"WARNING: {w}" for w in r.warnings + warns]
        call = _call("bootstrap_ci", column=args.column, statistic=args.statistic, group_col=args.group_col,
                     groups=args.groups, denominator=args.denominator,
                     percentile=args.percentile if args.statistic == "percentile" else None)
        return _out(ctx, args.data, call, lines, ui, r)


# ---------------------------------------------------------------- experiment planning


class PlanInput(BaseModel):
    data: DataRef | None = Field(None, description="Optional historical data to estimate the baseline from.")
    metric_col: str | None = Field(None, description="With data: the metric column (0/1 or numeric).")
    baseline: float | None = Field(None, description="Current conversion rate (0-1) or mean.")
    std: float | None = Field(None, description="Standard deviation, for a continuous metric.")
    mde_rel: float | None = Field(None, description="Smallest relative lift worth detecting, e.g. 0.05 for +5%.")
    mde_abs: float | None = Field(None, description="Or the smallest absolute lift.")
    metric_kind: Literal["binary", "continuous"] | None = None
    alpha: float = Field(0.05, gt=0, lt=0.5)
    power: float = Field(0.8, gt=0.5, lt=1)
    variants: int = Field(2, ge=2, le=10, description="Number of arms including the control.")
    daily_traffic: float | None = Field(None, gt=0, description="Eligible users per day, for the run time.")

    @model_validator(mode="after")
    def _needs_baseline(self):
        if self.baseline is None and not (self.data and self.metric_col):
            raise ValueError("give baseline, or data with metric_col to estimate it")
        return self


class PlanExperimentTool(Tool):
    name = "plan_experiment"
    description = (
        "Plan an A/B test before running it: sample size per variant to detect a given lift at the chosen power "
        "and alpha (Bonferroni across several treatments), run time at a daily traffic, and a table of sample size "
        "by lift. The baseline can be estimated from historical data."
    )
    Input = PlanInput

    async def run(self, args: PlanInput, ctx: ToolContext) -> ToolOutput:
        df, warns = (await ctx.load(args.data)) if args.data else (None, [])
        r = await asyncio.to_thread(
            plan_experiment, args.baseline, args.mde_rel, args.mde_abs, args.std, args.metric_kind, args.alpha,
            args.power, args.variants, args.daily_traffic, df, args.metric_col)
        ui: list = [MetricsBlock(items=[
            Metric(label="Per variant", value=f"{r.n_per_variant:,}", detail=f"{r.n_total:,} total"),
            Metric(label="Lift to detect", value=f"{r.mde_abs:+.4g}",
                   detail=None if r.mde_rel is None else f"{r.mde_rel:+.1%} relative"),
            Metric(label="Run time", value="n/a" if r.days is None else f"{r.days:.1f} days"),
            Metric(label="Power / alpha", value=f"{r.power:.0%} / {r.alpha:g}"),
        ]), TableBlock(columns=["relative lift", "n per variant"],
                       rows=[[f"{lift:+.0%}", n] for lift, n in r.sensitivity], total_rows=len(r.sensitivity)),
            _notes(r.interpretation, r.warnings + warns)]
        lines = [r.interpretation, f"n_per_variant={r.n_per_variant} n_total={r.n_total} days={r.days} "
                 f"alpha_per_comparison={r.alpha_per_comparison:.4g}",
                 "sensitivity: " + ", ".join(f"{lift:+.0%}->{n}" for lift, n in r.sensitivity)]
        lines += [f"NOTE: {w}" for w in r.warnings + warns]
        call = (f"plan_experiment(baseline={r.baseline!r}, mde_abs={r.mde_abs!r}, std={r.std!r}, "
                f"metric_kind={r.metric_kind!r}, alpha={r.alpha!r}, power={r.power!r}, variants={r.variants!r}, "
                f"daily_traffic={args.daily_traffic!r})")
        code = call
        if args.data:
            code = record(ctx, args.data, call)
        else:
            ctx.notebook.add_python(call, [])
        return ToolOutput(summary="\n".join(lines)[: ctx.settings.model_summary_chars], ui=ui, code=code,
                          language="python", data=r.model_dump())

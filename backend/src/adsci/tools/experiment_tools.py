"""Agent tools for A/B tests, cohort retention and what-if scenarios."""

from __future__ import annotations

import asyncio
from typing import Literal

import plotly.graph_objects as go
from pydantic import BaseModel, Field

from adsci.analytics.cohorts import cohort_retention
from adsci.analytics.experiments import ab_test
from adsci.analytics.scenarios import what_if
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


def _p(p: float) -> str:
    return "< 0.001" if p < 0.001 else f"{p:.4f}"


class ABTestInput(BaseModel):
    data: DataRef
    variant_col: str = Field(description="Column holding the assigned variant (2-4 levels).")
    metric_col: str = Field(description="Outcome column: 0/1 for conversion, or numeric.")
    control: str | None = Field(default=None, description="Control level; guessed from the names/sizes when omitted.")
    alpha: float = 0.05
    covariate_col: str | None = Field(
        default=None,
        description="Optional pre-experiment numeric covariate (e.g. the same metric before assignment) for CUPED "
        "variance reduction. Never use a column measured after assignment.",
    )
    expected_split: dict[str, float] | None = Field(
        default=None, description='Planned traffic share per variant for the sample-ratio check, e.g. {"A": 0.9, "B": 0.1}; default equal.'
    )


class ABTestTool(Tool):
    name = "ab_test"
    description = (
        "A/B test readout: per-variant rate/mean with CI, absolute and relative lift with CIs, Holm-adjusted p-values, "
        "a sample-ratio-mismatch check against the planned split, the minimum detectable effect, and optional CUPED "
        "variance reduction with a pre-experiment covariate. Use it for any experiment question."
    )
    Input = ABTestInput

    async def run(self, args: ABTestInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(ab_test, df, args.variant_col, args.metric_col, args.control, args.alpha,
                                    args.covariate_col, args.expected_split)
        call = f"ab_test(df, variant_col={args.variant_col!r}, metric_col={args.metric_col!r}"
        call += (f", control={args.control!r}" if args.control else "")
        call += (f", alpha={args.alpha!r}" if args.alpha != 0.05 else "")
        call += (f", covariate_col={args.covariate_col!r}" if args.covariate_col else "")
        call += (f", expected_split={args.expected_split!r}" if args.expected_split else "") + ")"
        pct = r.metric_kind == "binary"
        fmt = (lambda v: f"{v:.2%}") if pct else (lambda v: f"{v:.4g}")
        best = min(r.variants, key=lambda v: v.p_adjusted)
        ui: list = [MetricsBlock(items=[
            Metric(label="Control", value=fmt(r.control_mean), detail=f"{r.control} (n={r.control_n:,})"),
            Metric(label=f"Lift ({best.variant})", value=fmt(best.abs_lift),
                   detail="n/a" if best.rel_lift is None else (
                       f"{best.rel_lift:+.1%} relative" + (
                           f" [{best.rel_lift_ci[0]:+.1%}, {best.rel_lift_ci[1]:+.1%}]" if best.rel_lift_ci else ""))),
            Metric(label="p (Holm)", value=_p(best.p_adjusted), detail="significant" if best.significant else "not significant"),
            Metric(label="MDE (80% power)", value=fmt(r.mde_abs),
                   detail="n/a" if r.mde_rel is None else f"{r.mde_rel:.1%} relative"),
        ])]
        ui.append(TableBlock(
            columns=["variant", "n", "mean", "ci_low", "ci_high", "abs_lift", "lift_ci_low", "lift_ci_high",
                     "rel_lift", "rel_lift_ci_low", "rel_lift_ci_high", "p_adjusted"],
            rows=[[r.control, r.control_n, round(r.control_mean, 5),
                   *([round(r.control_ci[0], 5), round(r.control_ci[1], 5)] if r.control_ci else [None, None]),
                   None, None, None, None, None, None, None]] + [
                [v.variant, v.n, round(v.mean, 5), round(v.ci_low, 5), round(v.ci_high, 5), round(v.abs_lift, 5),
                 round(v.abs_lift_ci[0], 5), round(v.abs_lift_ci[1], 5),
                 None if v.rel_lift is None else round(v.rel_lift, 5),
                 *([round(v.rel_lift_ci[0], 5), round(v.rel_lift_ci[1], 5)] if v.rel_lift_ci else [None, None]),
                 round(v.p_adjusted, 5)]
                for v in r.variants],
            total_rows=len(r.variants) + 1,
        ))
        names = [r.control] + [v.variant for v in r.variants]
        means = [r.control_mean] + [v.mean for v in r.variants]
        c_lo, c_hi = r.control_ci or (r.control_mean, r.control_mean)
        lows = [r.control_mean - c_lo] + [v.mean - v.ci_low for v in r.variants]
        highs = [c_hi - r.control_mean] + [v.ci_high - v.mean for v in r.variants]
        fig = go.Figure(go.Bar(x=names, y=means, error_y=dict(type="data", symmetric=False, array=highs, arrayminus=lows)))
        title = f"{args.metric_col} by {args.variant_col}"
        fig.update_layout(title=title, yaxis_title=args.metric_col)
        ui.append(ChartBlock(figure=figure_to_plain(fig), title=title))
        notes = list(r.notes) + warns
        if r.srm_detected:
            notes.insert(0, f"Sample ratio mismatch (p={r.srm_p_value:.2g}): assignment looks broken; do not trust the lift.")
        if notes:
            ui.append(TextBlock(format="markdown", text="\n".join(f"- {n}" for n in notes)))

        lines = [f"{args.metric_col} ({r.metric_kind}) by {args.variant_col}; control={r.control} n={r.control_n} mean={r.control_mean:.6g}"]
        for v in r.variants:
            rel = "n/a" if v.rel_lift is None else f"{v.rel_lift:.4g}"
            if v.rel_lift_ci:
                rel += f" CI=[{v.rel_lift_ci[0]:.4g}, {v.rel_lift_ci[1]:.4g}]"
            lines.append(
                f"{v.variant}: n={v.n} mean={v.mean:.6g} CI=[{v.ci_low:.6g}, {v.ci_high:.6g}] abs_lift={v.abs_lift:.6g} "
                f"CI=[{v.abs_lift_ci[0]:.6g}, {v.abs_lift_ci[1]:.6g}] rel_lift={rel} p={v.p_value:.4g} "
                f"p_holm={v.p_adjusted:.4g} significant={v.significant}"
            )
        mde_rel = "n/a" if r.mde_rel is None else f"{r.mde_rel:.4g}"
        lines.append(f"SRM p={r.srm_p_value:.4g} detected={r.srm_detected} (expected split {r.expected_split}); "
                     f"MDE at 80% power: abs={r.mde_abs:.6g} rel={mde_rel}")
        if r.cuped:
            lines.append(f"CUPED covariate={r.cuped_covariate} variance_reduction={r.variance_reduction:.4g}")
        lines += [f"NOTE: {n}" for n in notes]
        return ToolOutput(
            summary="\n".join(lines)[: ctx.settings.model_summary_chars],
            ui=ui, code=record(ctx, args.data, call), language="python", data=r.model_dump(),
        )


class CohortInput(BaseModel):
    data: DataRef
    entity_col: str = Field(description="Entity (e.g. customer) id column.")
    date_col: str = Field(description="Event date column.")
    freq: Literal["W", "M", "Q"] = "M"
    max_cohorts: int = 24
    max_periods: int = 24


class CohortTool(Tool):
    name = "cohort_retention"
    description = (
        "Cohort retention matrix: cohort = period of an entity's first event, cell = share of the cohort active again "
        "k periods later, plus the size-weighted mean retention curve. Use it for retention / repeat-purchase questions."
    )
    Input = CohortInput

    async def run(self, args: CohortInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(
            cohort_retention, df, args.entity_col, args.date_col, args.freq, args.max_cohorts, args.max_periods)
        call = f"cohort_retention(df, entity_col={args.entity_col!r}, date_col={args.date_col!r}, freq={args.freq!r})"
        heat = go.Figure(go.Heatmap(
            z=r.matrix, x=[f"+{p}" for p in r.periods], y=r.cohorts, colorscale="Blues", zmin=0, zmax=100,
            colorbar=dict(title="% active")))
        heat.update_layout(title="Retention by cohort", xaxis_title="Periods since first event",
                           yaxis=dict(autorange="reversed"))
        curve = go.Figure(go.Scatter(x=r.periods, y=r.mean_curve, mode="lines+markers"))
        curve.update_layout(title="Mean retention curve", xaxis_title="Periods since first event",
                            yaxis_title="% active")
        first = next((v for v in r.mean_curve[1:2] if v is not None), None)
        ui: list = [
            MetricsBlock(items=[
                Metric(label="Cohorts", value=str(len(r.cohorts))),
                Metric(label="Entities", value=f"{sum(r.sizes):,}"),
                Metric(label="Period-1 retention", value="n/a" if first is None else f"{first:.1f}%"),
            ]),
            ChartBlock(figure=figure_to_plain(heat), title="Retention by cohort"),
            ChartBlock(figure=figure_to_plain(curve), title="Mean retention curve"),
        ]
        notes = list(warns)
        if r.truncated:
            notes.append("Output truncated to the most recent cohorts / first periods.")
        if notes:
            ui.append(TextBlock(format="markdown", text="\n".join(f"- {n}" for n in notes)))
        curve_txt = ", ".join("n/a" if v is None else f"{v:.1f}" for v in r.mean_curve)
        lines = [
            f"{len(r.cohorts)} {r.freq} cohorts ({r.cohorts[0] if r.cohorts else '-'} .. {r.cohorts[-1] if r.cohorts else '-'}), "
            f"{sum(r.sizes)} entities; retention in % of cohort.",
            f"mean curve by period offset (0..{len(r.mean_curve) - 1}): {curve_txt}",
        ]
        lines += [f"cohort {c} (n={n}): " + ", ".join("-" if v is None else f"{v:.1f}" for v in row)
                  for c, n, row in zip(r.cohorts[-6:], r.sizes[-6:], r.matrix[-6:], strict=True)]
        lines += [f"NOTE: {n}" for n in notes]
        return ToolOutput(
            summary="\n".join(lines)[: ctx.settings.model_summary_chars],
            ui=ui, code=record(ctx, args.data, call), language="python", data=r.model_dump(),
        )


class WhatIfInput(BaseModel):
    data: DataRef
    target: str
    changes: dict[str, dict[Literal["set", "add", "multiply"], float | str]] = Field(
        description='Feature changes, one operation each, e.g. {"price": {"multiply": 1.1}, "plan": {"set": "pro"}}.'
    )
    features: list[str] | None = None


class WhatIfTool(Tool):
    name = "what_if"
    description = (
        "What-if scenario: fit the best model for `target`, apply feature changes (set/add/multiply) to every row and "
        "report the average predicted shift with a bootstrap CI. It is a model prediction, not a causal estimate."
    )
    Input = WhatIfInput

    async def run(self, args: WhatIfInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(what_if, df, args.target, args.changes, args.features)
        call = f"what_if(df, target={args.target!r}, changes={args.changes!r})"
        pct = r.task == "classification"
        fmt = (lambda v: f"{v:.2%}") if pct else (lambda v: f"{v:.4g}")
        label = f"Mean P({args.target})" if pct else f"Mean {args.target}"
        ui: list = [
            MetricsBlock(items=[
                Metric(label=f"Baseline {label}", value=fmt(r.baseline_mean)),
                Metric(label=f"Scenario {label}", value=fmt(r.scenario_mean)),
                Metric(label="Change", value=fmt(r.delta), detail=f"95% CI [{fmt(r.delta_ci[0])}, {fmt(r.delta_ci[1])}]"),
            ]),
            TextBlock(format="markdown", text=f"**{r.caveat}** Model: {r.model_name}, {r.n_rows:,} rows."
                      + "".join(f"\n\n- ⚠ {w}" for w in warns)),
        ]
        lines = [
            f"what-if on {args.target} ({r.task}, model={r.model_name}, n={r.n_rows}): changes={args.changes}",
            f"baseline_mean={r.baseline_mean:.6g} scenario_mean={r.scenario_mean:.6g} delta={r.delta:.6g} "
            f"CI95=[{r.delta_ci[0]:.6g}, {r.delta_ci[1]:.6g}]",
            r.caveat,
        ] + [f"WARNING: {w}" for w in warns]
        return ToolOutput(
            summary="\n".join(lines)[: ctx.settings.model_summary_chars],
            ui=ui, code=record(ctx, args.data, call), language="python", data=r.model_dump(),
        )

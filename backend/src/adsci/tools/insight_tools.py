"""Agent tools that explain a metric: what moved it between two periods, and how it relates to several factors at
once."""

from __future__ import annotations

import asyncio
from typing import Literal

import plotly.graph_objects as go
from pydantic import BaseModel, Field

from adsci.analytics.drivers import explain_change
from adsci.analytics.regression import regression_analysis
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


def _r(v: float | None, nd: int = 5) -> float | None:
    return None if v is None else round(v, nd)


def _g(v: float | None) -> str:
    if v is None:
        return "n/a"
    return f"{v:,.0f}" if abs(v) >= 10_000 else f"{v:.4g}"


class ExplainChangeInput(BaseModel):
    data: DataRef
    metric: str = Field(description="Numeric column to explain (revenue, a 0/1 conversion flag, order value...).")
    period_col: str = Field(
        description="Column that labels the two things being compared (e.g. a year or month column, or a "
        "'before'/'after' label made in SQL)."
    )
    baseline: str = Field(description="Value of period_col for the starting point, e.g. '2024-Q1'.")
    comparison: str = Field(description="Value of period_col for the period that changed, e.g. '2024-Q2'.")
    dimensions: list[str] = Field(min_length=1, max_length=5, description="Categorical columns to break the change down by.")
    agg: Literal["sum", "mean"] = Field(
        "sum", description="sum for totals (revenue, orders); mean for rates and averages (conversion, order value)."
    )


class ExplainChangeTool(Tool):
    name = "explain_change"
    description = (
        "Explain why a metric changed between two periods or groups: splits the change across the segments of each "
        "dimension so the contributions add up exactly, ranks the dimensions by how unevenly the change falls, and "
        "separates mix (segment shares shifting) from rate (segments' own averages changing) for averages, or "
        "volume from value per row for totals. Use it for 'why did X go up/down' questions."
    )
    Input = ExplainChangeInput

    async def run(self, args: ExplainChangeInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(explain_change, df, args.metric, args.period_col, args.baseline,
                                    args.comparison, args.dimensions, args.agg)
        call = (f"explain_change(df, metric={args.metric!r}, period_col={args.period_col!r}, baseline={args.baseline!r}, "
                f"comparison={args.comparison!r}, dimensions={args.dimensions!r}, agg={args.agg!r})")
        word = "Total" if r.agg == "sum" else "Average"
        lead = r.dimensions[0]
        items = [
            Metric(label=f"{word} {r.metric}", value=_g(r.comparison_value), detail=f"was {_g(r.baseline_value)}"),
            Metric(label="Change", value=_g(r.change),
                   detail="n/a" if r.rel_change is None else f"{r.rel_change:+.1%}"),
            Metric(label="Most uneven by", value=lead.dimension,
                   detail=f"top: {lead.segments[0].segment}" if lead.segments else None),
        ]
        if r.agg == "mean" and lead.mix_effect is not None:
            items.append(Metric(label="Rate / mix", value=f"{_g(lead.rate_effect)} / {_g(lead.mix_effect)}",
                                detail=f"by {lead.dimension}"))
        elif r.volume_effect is not None:
            items.append(Metric(label="Volume / per row", value=f"{_g(r.volume_effect)} / {_g(r.average_effect)}"))
        ui: list = [MetricsBlock(items=items)]

        segs = lead.segments
        fig = go.Figure(go.Waterfall(
            orientation="v",
            x=[str(r.baseline_label)] + [s.segment for s in segs] + (["other"] if lead.other_segments else [])
            + [str(r.comparison_label)],
            measure=["absolute"] + ["relative"] * (len(segs) + (1 if lead.other_segments else 0)) + ["total"],
            y=[r.baseline_value] + [s.contribution for s in segs]
            + ([r.change - sum(s.contribution for s in segs)] if lead.other_segments else []) + [r.comparison_value],
        ))
        title = f"{word} {r.metric}: {r.baseline_label} to {r.comparison_label}, by {lead.dimension}"
        fig.update_layout(title=title, showlegend=False)
        ui.append(ChartBlock(figure=figure_to_plain(fig), title=title))

        for d in r.dimensions:
            if r.agg == "mean":
                cols = ["segment", "baseline mean", "comparison mean", "baseline share", "comparison share",
                        "rate effect", "mix effect", "contribution", "share of change"]
                rows = [[s.segment, round(s.baseline, 5), round(s.comparison, 5), round(s.baseline_weight or 0, 4),
                         round(s.comparison_weight or 0, 4), round(s.rate_effect or 0, 5), round(s.mix_effect or 0, 5),
                         round(s.contribution, 5), None if s.share_of_change is None else round(s.share_of_change, 4)]
                        for s in d.segments]
            else:
                cols = ["segment", "baseline", "comparison", "change", "share of change"]
                rows = [[s.segment, round(s.baseline, 4), round(s.comparison, 4), round(s.contribution, 4),
                         None if s.share_of_change is None else round(s.share_of_change, 4)] for s in d.segments]
            noise = "" if d.noise_unevenness is None else f", {d.noise_unevenness:.2f} by chance"
            ui.append(TextBlock(format="markdown", text=f"**By {d.dimension}** (unevenness {d.unevenness:.2f}{noise})"))
            ui.append(TableBlock(columns=cols, rows=rows, total_rows=len(d.segments) + d.other_segments))
        notes = r.warnings + warns
        ui.append(TextBlock(format="markdown", text=r.summary + ("\n\n" + "\n".join(f"- ⚠ {n}" for n in notes)
                                                                 if notes else "")))

        lines = [r.summary,
                 f"n_baseline={r.n_baseline} n_comparison={r.n_comparison} baseline={r.baseline_value:.6g} "
                 f"comparison={r.comparison_value:.6g} change={r.change:.6g}"
                 + ("" if r.rel_change is None else f" rel_change={r.rel_change:.4g}")]
        if r.volume_effect is not None:
            lines.append(f"volume_effect={r.volume_effect:.6g} per_row_effect={r.average_effect:.6g}")
        if r.p_value is not None:
            lines.append(f"Welch p for the overall change: {r.p_value:.4g}")
        for d in r.dimensions:
            head = (f"By {d.dimension} (unevenness {d.unevenness:.3f}, chance level {d.noise_unevenness or 0:.3f}, "
                    f"signal {d.signal or 0:.2f} sd, concentration {d.concentration:.3f}")
            if d.mix_effect is not None:
                head += f", rate {d.rate_effect:.6g}, mix {d.mix_effect:.6g}"
            lines.append(head + "):")
            for s in d.segments:
                share = "n/a" if s.share_of_change is None else f"{s.share_of_change:.4g}"
                lines.append(f"  {s.segment}: {s.baseline:.6g} -> {s.comparison:.6g}, contribution {s.contribution:.6g} "
                             f"(share {share})")
            if d.other_segments:
                lines.append(f"  ... and {d.other_segments} smaller segments")
        lines += [f"WARNING: {w}" for w in notes]
        return ToolOutput(summary="\n".join(lines)[: ctx.settings.model_summary_chars], ui=ui,
                          code=record(ctx, args.data, call), language="python", data=r.model_dump())


class RegressionInput(BaseModel):
    data: DataRef
    target: str = Field(description="Outcome column: numeric for linear regression, 0/1 for logistic.")
    predictors: list[str] = Field(min_length=1, description="Predictor columns, including the controls.")
    kind: Literal["ols", "logit"] | None = Field(None, description="Default: logit for a 0/1 target, else OLS.")


class RegressionTool(Tool):
    name = "regression_analysis"
    description = (
        "Regression with controls: OLS (numeric outcome, HC3 robust errors) or logistic (0/1 outcome, robust sandwich "
        "errors, near-separation flagged). "
        "Reports each coefficient with a 95% CI and p-value (odds ratios for logistic, standardized coefficients for "
        "OLS), the reference level of each categorical, R², and checks for multicollinearity (VIF) and thin data. "
        "Use it for 'how does Y relate to X once we account for Z' questions; train_model is for prediction."
    )
    Input = RegressionInput

    async def run(self, args: RegressionInput, ctx: ToolContext) -> ToolOutput:
        df, warns = await ctx.load(args.data)
        r = await asyncio.to_thread(regression_analysis, df, args.target, args.predictors, args.kind)
        call = f"regression_analysis(df, target={args.target!r}, predictors={args.predictors!r}" + (
            f", kind={args.kind!r})" if args.kind else ")")
        fit = (Metric(label="R²", value=f"{r.r2:.3f}", detail=f"adjusted {r.adj_r2:.3f}") if r.kind == "ols"
               else Metric(label="Pseudo R²", value=f"{r.pseudo_r2:.3f}", detail="McFadden"))
        ui: list = [MetricsBlock(items=[
            Metric(label="Model", value="Linear (OLS)" if r.kind == "ols" else "Logistic"),
            fit,
            Metric(label="Rows", value=f"{r.n:,}", detail=f"{r.n_terms} terms"),
            Metric(label="Overall p", value="< 0.001" if r.f_or_lr_p < 0.001 else f"{r.f_or_lr_p:.4f}"),
        ])]
        if r.kind == "logit":
            cols = ["term", "odds ratio", "OR ci_low", "OR ci_high", "coef", "p_value", "VIF"]
            rows = [[c.term + (" (unstable)" if c.unstable else ""), round(c.odds_ratio, 5),
                     *([round(c.or_ci[0], 5), round(c.or_ci[1], 5)] if c.or_ci else [None, None]), round(c.coef, 5),
                     round(c.p_value, 6), None if c.vif is None else round(c.vif, 2)] for c in r.coefficients]
        else:
            cols = ["term", "coef", "ci_low", "ci_high", "std coef", "p_value", "VIF"]
            rows = [[c.term, round(c.coef, 5), _r(c.ci_low), _r(c.ci_high),
                     None if c.std_coef is None else round(c.std_coef, 4), round(c.p_value, 6),
                     None if c.vif is None else round(c.vif, 2)] for c in r.coefficients]
        ui.append(TableBlock(columns=cols, rows=rows, total_rows=len(rows)))
        shown = [c for c in r.coefficients if not c.unstable][:20][::-1]
        if r.kind == "logit":
            x = [c.odds_ratio for c in shown]
            err_hi = [c.or_ci[1] - c.odds_ratio for c in shown]
            err_lo = [c.odds_ratio - c.or_ci[0] for c in shown]
            axis, ref = "odds ratio (log scale)", 1.0
        else:
            x = [c.coef for c in shown]
            err_hi = [c.ci_high - c.coef for c in shown]
            err_lo = [c.coef - c.ci_low for c in shown]
            axis, ref = "coefficient", 0.0
        fig = go.Figure(go.Scatter(
            x=x, y=[c.term for c in shown], mode="markers",
            error_x=dict(type="data", symmetric=False, array=err_hi, arrayminus=err_lo),
        ))
        fig.add_vline(x=ref, line_dash="dash")
        title = f"{args.target}: coefficients with 95% CIs"
        fig.update_layout(title=title, xaxis_title=axis, xaxis_type="log" if r.kind == "logit" else None)
        ui.append(ChartBlock(figure=figure_to_plain(fig), title=title))
        notes = [f"dropped `{c}`: {why}" for c, why in r.dropped] + r.warnings + warns
        ui.append(TextBlock(format="markdown", text=r.interpretation + ("\n\n" + "\n".join(f"- ⚠ {n}" for n in notes)
                                                                        if notes else "")))

        lines = [r.interpretation,
                 f"kind={r.kind} n={r.n} terms={r.n_terms} "
                 + (f"R2={r.r2:.4g} adj_R2={r.adj_r2:.4g}" if r.kind == "ols" else f"pseudo_R2={r.pseudo_r2:.4g}")
                 + f" overall_p={r.f_or_lr_p:.4g}",
                 "references: " + (", ".join(f"{k}={v}" for k, v in r.references.items()) or "none")]
        for c in r.coefficients:
            if c.unstable:
                lines.append(f"{c.term}: coef={c.coef:.6g} UNSTABLE (near-separation; no valid CI or p-value)")
                continue
            extra = (f" OR={c.odds_ratio:.4g} OR_CI=[{c.or_ci[0]:.4g}, {c.or_ci[1]:.4g}]" if c.or_ci
                     else (f" std_coef={c.std_coef:.4g}" if c.std_coef is not None else ""))
            vif = "" if c.vif is None else f" VIF={c.vif:.3g}"
            lines.append(f"{c.term}: coef={c.coef:.6g} CI=[{c.ci_low:.6g}, {c.ci_high:.6g}] p={c.p_value:.4g}{extra}{vif}")
        lines += [f"WARNING: {n}" for n in notes]
        return ToolOutput(summary="\n".join(lines)[: ctx.settings.model_summary_chars], ui=ui,
                          code=record(ctx, args.data, call), language="python", data=r.model_dump())

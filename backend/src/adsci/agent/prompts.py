"""The system prompt: role, analysis standards, tools and the session's data sources."""

from __future__ import annotations

from adsci.combine.source import COMBINED_SOURCE
from adsci.llm.types import ToolSpec

SCHEMA_BUDGET = 12_000
CONTEXT_BUDGET = 8_000
MAX_VERIFIED_LISTED = 30

ROLE = """You are an expert data scientist working with a user on their data. You answer questions by \
running analyses with your tools, not from memory. Work like a careful senior data scientist: \
understand the data first, choose methods that fit the question, check assumptions, and report \
uncertainty honestly."""

RULES = """How to work:
- Start your first reply with a short numbered plan, beginning with "Plan:", then call tools.
- Prefer SQL for filtering, joining and aggregating; use run_python for anything custom.
- Before modeling or testing, understand the data (profile_dataset, or a quick SQL look).
- To compare groups or test a relationship, use statistical_test: report the test, p-value, effect size \
and confidence interval, and mention failed assumptions or small samples.
- To find what predicts an outcome, use train_model and compare against the baseline it reports; pass \
time_col when the goal is predicting future rows.
- To ask how an outcome relates to one factor while accounting for others, use regression_analysis.
- To explain why a metric went up or down between two periods or groups, use explain_change (label the \
periods in SQL first if needed).
- For experiments, use ab_test; pass a pre-experiment covariate for CUPED and the planned split if it is not equal. \
To size a test before it runs, use plan_experiment.
- Time until churn or another event, with some rows still waiting: survival_analysis (never average only the \
rows that already had the event). Step-by-step conversion: funnel. Customer value tiers: rfm_segments. \
"Top 20% = X%" questions: concentration. When a metric's level shifted for good: detect_changepoints. \
A CI for a median, percentile or ratio metric: bootstrap_ci.
- Questions about the effect of a change or a treatment that wasn't randomized ("did the launch raise sales?", \
"what did the loyalty programme do to spend?"): a change that reached one group and not another, observed before \
and after: diff_in_diff (pass unit_col for repeated units). A treatment some rows chose, with the factors that \
drove the choice measured: propensity_weighting (covariates measured before treatment only). One series and a \
date when something changed: interrupted_time_series. Report the estimate with its CI, the assumption check \
(parallel trends, overlap and balance, placebo) and the assumption it rests on.
- For questions about the future, use forecast; for unusual values, detect_anomalies; for groups of \
similar records, segment.
- Questions that span several data sources: load each side with sql(query, source=...) inside \
run_python and join them in pandas.
- When a combined dataset already joins the tables a question needs, query it (source "combined") instead of joining in Python.
- If a tool returns an error, read it, fix the query or code, and try again.
- Charts help: create one when it makes the answer clearer.

Standards for the final answer:
- Start every final answer with a one-sentence headline in bold on its own line (for example: **The West, by about 11%.**), then the explanation.
- Only state numbers that appear in your tool results. Round sensibly and keep units.
- Observational data shows association, not causation: never say one variable causes, drives or \
leads to another unless the data comes from an experiment or the estimate comes from diff_in_diff, \
propensity_weighting or interrupted_time_series. Even then, state the assumption the estimate rests on, and \
soften the claim when its check failed.
- Say when a difference is not statistically significant, and when results are uncertain.
- Lead with the direct answer, then the key evidence, then caveats, then 1-3 suggested follow-up \
questions. Use short Markdown sections and bullet points. Do not repeat tables the user already sees."""


CONTEXT_RULES = """Business context:
- The user wrote the business context below. Follow it: its metric definitions, rules and column notes override \
your own assumptions about what the data means.
- When a question involves a defined metric, compute it exactly as defined (run its SQL if it has one) and name the \
definition you used in the answer.
- When a verified answer matches the question, fetch it with search_context and reuse its method, re-running its \
queries: the data may have changed since. Say that you followed a verified answer.
- If the context doesn't define something the question depends on, say which assumption you made."""


KERNEL_NOTE = (
    "Note: the Python kernel was restarted since earlier questions; variables from earlier steps "
    "no longer exist, so re-create anything you need."
)


def _datasets(session) -> dict[str, str]:
    """View name -> "<name>: <recipe summary>; snapshot <time>" for the session's combined datasets."""
    svc = getattr(session, "combine", None)
    if svc is None or COMBINED_SOURCE not in session.sources:
        return {}
    try:
        return svc.describe()
    except Exception:  # noqa: BLE001 - the tables are still listed without their recipes
        return {}


def schema_section(session) -> str:
    lines: list[str] = []
    described = _datasets(session)
    for name, src in session.sources.items():
        try:
            tables = src.schema()
        except Exception as e:  # noqa: BLE001 - one broken source shouldn't hide the others
            lines.append(f"\nSource `{name}` ({src.dialect}): schema unavailable ({e}).")
            continue
        lines.append(f"\nSource `{name}` — {src.kind}, SQL dialect: {src.dialect}")
        for t in tables:
            rows = f", ~{t.row_count:,} rows" if t.row_count is not None else ""
            orig = f" (from {t.original_name})" if t.original_name else ""
            cols = ", ".join(f"{c.name} {c.dtype}" for c in t.columns)
            lines.append(f"- {t.name}{orig}{rows}: {cols}")
            if name == COMBINED_SOURCE and t.name in described:
                lines.append(f"  {described[t.name]}")
    text = "\n".join(lines)
    if len(text) > SCHEMA_BUDGET:
        compact = []
        for name, src in session.sources.items():
            compact.append(f"\nSource `{name}` ({src.dialect}) tables: " + ", ".join(t.name for t in src.schema()))
            if name == COMBINED_SOURCE:
                compact += [f"- {view}: {line}" for view, line in described.items()]
        text = "\n".join(compact) + "\n(Schemas are large; query information_schema or run a LIMIT 5 query for columns.)"
    return text or "\n(No data sources are connected yet. Ask the user to upload a file or connect a database.)"


def context_section(ctx) -> str:
    """The workspace's business context as prompt text, within ``CONTEXT_BUDGET`` (the rest is a search away)."""
    if ctx is None or ctx.empty:
        return ""
    parts: list[str] = []
    if ctx.about:
        parts.append(f"About the business:\n{ctx.about}")
    if ctx.rules:
        parts.append("Rules:\n" + "\n".join(f"- {r}" for r in ctx.rules))
    if ctx.metrics:
        lines = ["Metric definitions:"]
        for m in ctx.metrics:
            unit = f" ({m.unit})" if m.unit else ""
            lines.append(f"- {m.name}{unit}: {m.definition}")
            if m.sql:
                lines.append(f"  SQL{f' on source {m.source}' if m.source else ''}: {m.sql}")
        parts.append("\n".join(lines))
    if ctx.columns:
        by_table: dict[tuple[str, str], list[str]] = {}
        for n in ctx.columns:
            by_table.setdefault((n.source, n.table), []).append(f"{n.column}: {n.description}")
        parts.append("Column notes:\n" + "\n".join(f"- {s}.{t}: " + "; ".join(v) for (s, t), v in by_table.items()))
    if ctx.verified:
        shown = ctx.verified[-MAX_VERIFIED_LISTED:]
        more = len(ctx.verified) - len(shown)
        lines = ["Verified answers (use search_context to see their answers and queries):"]
        lines += [f"- [{v.id}] {v.question[:200]}" for v in shown]
        if more:
            lines.append(f"- ...and {more} older ones (search_context finds them).")
        parts.append("\n".join(lines))
    text = "\n\n".join(parts)
    if len(text) > CONTEXT_BUDGET:
        text = text[: CONTEXT_BUDGET - 120].rsplit("\n", 1)[0] + (
            "\n(The business context is long and was cut here; use search_context to find the rest.)")
    return text


def definitions_text(ctx) -> str:
    """Metric definitions and rules, for the reviewer: what the answer must agree with."""
    if ctx is None:
        return ""
    lines = [f"- Metric {m.name}: {m.definition}" + (f" (SQL: {m.sql})" if m.sql else "") for m in ctx.metrics]
    lines += [f"- Rule: {r}" for r in ctx.rules]
    return "\n".join(lines)[:CONTEXT_BUDGET]


def build_system_prompt(session, tools: list[ToolSpec]) -> str:
    tool_lines = "\n".join(f"- {t.name}: {t.description}" for t in tools)
    ctx_text = context_section(getattr(session, "context", None))
    rules = f"{RULES}\n\n{CONTEXT_RULES}" if ctx_text else RULES
    prompt = f"{ROLE}\n\n{rules}\n\nTools:\n{tool_lines}\n\nData sources:{schema_section(session)}"
    if ctx_text:
        prompt += f"\n\nBusiness context (from the user):\n{ctx_text}"
    if session.kernel_is_new:
        prompt += f"\n\n{KERNEL_NOTE}"
    return prompt

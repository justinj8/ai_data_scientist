import pytest

from adsci.tools.base import default_registry

CUSTOMERS = {"source": "files", "sql": "select * from customers"}


async def _run(ctx, name, args):
    out = await default_registry().execute(name, args, ctx)
    assert not out.is_error, out.summary
    return out


async def test_profile_tool(ctx_customers):
    ctx = ctx_customers
    out = await _run(ctx, "profile_dataset", {"data": CUSTOMERS, "target": "churned"})
    kinds = [b.type for b in out.ui]
    assert kinds[0] == "metrics" and "table" in kinds and "chart" in kinds
    assert "customer_id" in out.summary and "id_like" in out.summary
    assert out.data["n_rows"] == 5000
    assert "profile_frame(" in out.code and len(ctx.session.notebook.cells) == 1


async def test_stats_tool_group_comparison(ctx):
    out = await _run(ctx, "statistical_test", {
        "data": {"source": "files", "sql": "select plan, monthly_spend from customers"},
        "kind": "compare_groups", "value": "monthly_spend", "group": "plan",
    })
    assert out.data["p_value"] < 0.001 and "effect" in out.summary.lower()
    assert any(b.type == "chart" for b in out.ui)
    assert "compare_groups(" in out.code


async def test_stats_tool_missing_args_is_helpful_error(ctx):
    out = await default_registry().execute("statistical_test", {
        "data": CUSTOMERS, "kind": "compare_groups", "value": "monthly_spend"}, ctx)
    assert out.is_error and "group" in out.summary


async def test_train_model_tool(ctx):
    out = await _run(ctx, "train_model", {"data": CUSTOMERS, "target": "churned"})
    assert out.data["task"] == "classification"
    assert "baseline" in out.summary and "customer_id" in out.summary
    assert any(b.type == "chart" for b in out.ui) and "train_and_evaluate(" in out.code


DAILY = {"source": "files", "sql": "select order_date, sum(revenue) as revenue from orders group by 1"}


async def test_forecast_tool(ctx):
    out = await _run(ctx, "forecast", {"data": DAILY, "date_col": "order_date", "value_col": "revenue", "horizon": 14})
    assert len(out.data["forecast"]) == 14 and "MAPE" in out.summary
    assert any(b.type == "chart" for b in out.ui) and "forecast_series(" in out.code


async def test_anomaly_tool(ctx):
    out = await _run(ctx, "detect_anomalies", {"data": DAILY, "date_col": "order_date", "value_col": "revenue"})
    assert "2024-11-05" in out.summary and "detect_anomalies(" in out.code


async def test_segment_tool(ctx):
    out = await _run(ctx, "segment", {"data": CUSTOMERS, "features": ["tenure_months", "monthly_spend", "nps"]})
    assert out.data["k"] >= 2 and "silhouette" in out.summary.lower()
    assert "labels" not in out.data  # per-row labels are too big for grounding data


async def test_cpu_heavy_tools_run_off_the_event_loop(ctx, monkeypatch):
    import threading

    import adsci.tools.chart_tool as chart_tool
    import adsci.tools.profile_tool as profile_tool
    import adsci.tools.stats_tool as stats_tool

    seen = []
    real_profile, real_compare, real_build = profile_tool.profile_frame, stats_tool.compare_groups, chart_tool.build_figure

    def spy(fn):
        def wrapper(*a, **k):
            seen.append(threading.current_thread() is threading.main_thread())
            return fn(*a, **k)
        return wrapper

    monkeypatch.setattr(profile_tool, "profile_frame", spy(real_profile))
    monkeypatch.setattr(stats_tool, "compare_groups", spy(real_compare))
    monkeypatch.setattr(chart_tool, "build_figure", spy(real_build))
    await _run(ctx, "profile_dataset", {"data": CUSTOMERS})
    await _run(ctx, "statistical_test", {"data": CUSTOMERS, "kind": "compare_groups", "value": "nps", "group": "plan"})
    await _run(ctx, "create_chart", {"data": CUSTOMERS, "kind": "bar", "x": "plan", "y": "nps", "agg": "mean", "title": "t"})
    assert seen == [False, False, False]


EXPERIMENT = {"source": "files", "sql": "SELECT * FROM experiment"}


def test_new_tools_registered():
    from adsci.tools import registry_tools

    assert {"ab_test", "cohort_retention", "what_if"} <= {t.name for t in registry_tools()}


async def test_ab_test_tool(ctx):
    out = await _run(ctx, "ab_test", {"data": EXPERIMENT, "variant_col": "variant", "metric_col": "converted"})
    kinds = [b.type for b in out.ui]
    assert kinds[0] == "metrics" and "table" in kinds and "chart" in kinds
    assert out.data["metric_kind"] == "binary" and out.data["variants"]
    assert "ab_test(" in out.code and "variant_col='variant'" in out.code


async def test_cohort_tool(ctx):
    out = await _run(ctx, "cohort_retention", {
        "data": {"source": "files", "sql": "SELECT customer_id, order_date FROM orders"},
        "entity_col": "customer_id", "date_col": "order_date"})
    assert sum(b.type == "chart" for b in out.ui) == 2
    assert out.data["cohorts"] and "cohort_retention(" in out.code


async def test_what_if_tool(ctx):
    out = await _run(ctx, "what_if", {
        "data": CUSTOMERS, "target": "churned",
        "changes": {"last_login_days": {"multiply": 0.5}}})
    assert out.data["scenario_mean"] < out.data["baseline_mean"]
    assert any(b.type == "metrics" for b in out.ui) and any(b.type == "text" for b in out.ui)
    assert "Model prediction, not a causal estimate." in out.summary
    assert "what_if(" in out.code


async def test_what_if_tool_bad_change_is_error(ctx):
    out = await default_registry().execute("what_if", {
        "data": CUSTOMERS, "target": "churned", "changes": {"nope": {"set": 1}}}, ctx)
    assert out.is_error and "Unknown feature" in out.summary


ORDERS_BY_YEAR = {
    "source": "files",
    "sql": "select strftime(order_date, '%Y') as yr, region, channel, category, revenue from orders",
}


async def test_explain_change_tool(ctx):
    out = await _run(ctx, "explain_change", {
        "data": ORDERS_BY_YEAR, "metric": "revenue", "period_col": "yr", "baseline": "2023", "comparison": "2024",
        "dimensions": ["region", "channel"],
    })
    d = out.data
    for dim in d["dimensions"]:
        assert dim["other_segments"] == 0
        assert sum(s["contribution"] for s in dim["segments"]) == pytest.approx(d["change"])
    assert any(b.type == "chart" for b in out.ui) and "explain_change(" in out.code
    assert "not what caused it" in out.summary


async def test_regression_tool(ctx):
    out = await _run(ctx, "regression_analysis", {
        "data": CUSTOMERS, "target": "churned", "predictors": ["tenure_months", "plan", "last_login_days"],
    })
    assert out.data["kind"] == "logit" and out.data["references"] == {"plan": "basic"}
    assert "OR=" in out.summary and "regression_analysis(" in out.code


async def test_train_model_tool_time_split_and_effects(ctx):
    out = await _run(ctx, "train_model", {
        "data": {"source": "files", "sql": "select * from customers"}, "target": "churned", "time_col": "signup_date",
    })
    assert out.data["split"] == "time" and out.data["effects"] and out.data["confusion"]
    assert "time_col='signup_date'" in out.code


@pytest.mark.parametrize("name,args", [
    ("survival_analysis", {"data": CUSTOMERS, "duration_col": "tenure_months", "event_col": "churned",
                           "group_col": "plan", "covariates": ["support_tickets"]}),
    ("rfm_segments", {"data": {"source": "files", "sql": "select * from orders"}, "customer_col": "customer_id",
                      "date_col": "order_date", "value_col": "revenue"}),
    ("concentration", {"data": {"source": "files", "sql": "select * from orders"}, "value_col": "revenue",
                       "entity_col": "customer_id"}),
    ("detect_changepoints", {"data": DAILY, "date_col": "order_date", "value_col": "revenue"}),
    ("bootstrap_ci", {"data": {"source": "files", "sql": "select * from orders"}, "column": "revenue",
                      "statistic": "median", "group_col": "channel", "groups": ["web", "app"]}),
    ("plan_experiment", {"baseline": 0.1, "mde_rel": 0.1, "variants": 3}),
    ("plan_experiment", {"data": EXPERIMENT, "metric_col": "converted", "mde_rel": 0.05, "daily_traffic": 5000}),
    ("funnel", {"data": {"source": "files", "sql": "select customer_id, 1 as visited, units > 1 as multi, "
                         "units > 2 as bulk from orders"}, "steps": ["visited", "multi", "bulk"]}),
])
async def test_advanced_tools(ctx, name, args):
    out = await _run(ctx, name, args)
    assert out.summary and out.ui and out.code
    import json

    json.dumps(out.data)  # grounding data must serialize


ORDERS_MONTHLY_BY_REGION = {
    "source": "files",
    "sql": "select region, date_trunc('month', order_date) as month, sum(revenue) as revenue "
           "from orders group by 1, 2",
}


async def test_diff_in_diff_tool(ctx):
    out = await _run(ctx, "diff_in_diff", {
        "data": ORDERS_MONTHLY_BY_REGION, "outcome": "revenue", "group_col": "region", "treated_value": "West",
        "time_col": "month", "post_start": "2025-01-01", "unit_col": "region"})
    assert [b.type for b in out.ui][:2] == ["metrics", "chart"]
    assert "pre-trend test" in out.summary and "treated before" in out.summary
    assert "diff_in_diff(df, outcome='revenue'" in out.code
    assert "effect" in out.data and out.data["pre_periods"] == 24


async def test_propensity_tool(ctx):
    out = await _run(ctx, "propensity_weighting", {
        "data": {"source": "files", "sql": "select revenue, promo, region, category, channel from orders"},
        "outcome": "revenue", "treatment": "promo", "covariates": ["region", "category", "channel"]})
    assert out.data["n_treated"] > 0 and out.data["ci_low"] < out.data["effect"] < out.data["ci_high"]
    assert sum(b.type == "chart" for b in out.ui) == 2
    assert "balance" in out.summary and "propensity_weighting(df" in out.code


async def test_interrupted_time_series_tool(ctx):
    out = await _run(ctx, "interrupted_time_series", {
        "data": DAILY, "date_col": "order_date", "value_col": "revenue", "intervention": "2025-01-01"})
    assert "level_change=" in out.summary and "placebo_level_p=" in out.summary
    assert "series" not in out.data and out.data["pre_periods"] > 300
    assert "interrupted_time_series(df" in out.code


async def test_causal_tool_errors_go_back_to_the_model(ctx):
    out = await default_registry().execute("propensity_weighting", {
        "data": {"source": "files", "sql": "select revenue, promo, region from orders"},
        "outcome": "revenue", "treatment": "promo", "covariates": ["promo"]}, ctx)
    assert out.is_error and "can't also be covariates" in out.summary

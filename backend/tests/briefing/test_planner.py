import json

import pandas as pd
import pytest

from adsci.agent.verifier import ground
from adsci.briefing import Finding, TableFrame, headline_for, plan_findings


@pytest.fixture(scope="module")
def findings(sample):
    def t(n):
        return TableFrame("files", n, pd.read_csv(sample.dir / f"{n}.csv"), 0)

    return plan_findings([t("orders"), t("customers"), t("experiment")])


def by_kind(fs, k):
    return [f for f in fs if f.kind == k]


def test_trend(findings, sample):
    [f] = by_kind(findings, "trend")
    assert abs(f.metrics["growth"] - sample.gt["yoy_revenue_growth_2025"]) < 1e-3
    assert f.title == "Revenue grew 8.5% in 2025." and f.value == "+8.5%" and f.label == "Trend"
    assert f.id == "trend:orders:revenue"


def test_q4_seasonality(findings, sample):
    [f] = by_kind(findings, "seasonality")
    assert f.metrics["peak_quarter"] == "Q4" and abs(f.metrics["peak_share"] - sample.gt["q4_share_2024"]) < 5e-3
    assert f.title == "Q4 is the busiest quarter." and "Weekends run about 20% higher." in f.text


def test_west_difference(findings, sample):
    west = [f for f in by_kind(findings, "group_difference") if f.metrics["group_col"] == "region"]
    assert west and west[0].metrics["top_level"] == "West"
    assert abs(west[0].metrics["ratio"] - sample.gt["west_aov_ratio"]) < 0.01
    assert west[0].label == "By region" and west[0].value == "+11%"


def test_at_most_two_group_differences_per_table(findings):
    per_table = {}
    for f in by_kind(findings, "group_difference"):
        per_table[f.table] = per_table.get(f.table, 0) + 1
        assert f.metrics["p_value"] < 0.05
    assert per_table and max(per_table.values()) <= 2


def test_churn_driver(findings):
    [f] = by_kind(findings, "drivers")
    assert "last_login_days" in f.metrics["top_drivers"][:2]
    assert f.label == "Churn" and f.title == "19.9% of customers churned."
    assert "Region makes little difference." in f.text


def test_spikes(findings, sample):
    [f] = by_kind(findings, "anomalies")
    assert set(sample.gt["anomaly_spike_dates"]) <= set(f.evidence["dates"])


def test_ab(findings, sample):
    [f] = by_kind(findings, "ab_test")
    assert f.metrics["ci_low_pts"] < 1.5 < f.metrics["ci_high_pts"] and f.metrics["srm_detected"] is False
    assert f.value == "+1.0 pts" and f.title == "Variant B lifts conversion by 1.0 points."


def test_ab_test_ranks_in_top_three_and_definitional_groups_are_dropped(findings):
    assert "ab_test" in [f.kind for f in findings[:3]], [(f.kind, f.importance) for f in findings]
    for f in by_kind(findings, "group_difference"):
        assert f.metrics["variance_explained"] < 0.5, f.title
    assert not [f for f in by_kind(findings, "group_difference") if f.metrics["group_col"] == "plan"]


def test_charts_leave_the_left_margin_to_the_frontend(findings):
    charts = [f.chart for f in findings if f.chart]
    assert charts
    for chart in charts:
        assert "l" not in chart["layout"].get("margin", {})


def test_templates_ground(findings):
    for f in findings:
        assert ground(f"{f.title} {f.text}", [f.metrics, f.evidence], "") == [], f.id


def test_findings_sorted_with_stable_ids_and_plain_charts(findings):
    assert [f.importance for f in findings] == sorted((f.importance for f in findings), reverse=True)
    for f in findings:
        assert isinstance(f, Finding)
        assert f.id.startswith(f"{f.kind}:{f.table}:")
        if f.chart is not None:
            json.dumps(f.chart)
    assert findings[-1].kind == "data_quality"


@pytest.mark.parametrize("df", [
    pd.DataFrame({"note": ["a", "b", "c"]}),
    pd.DataFrame({"x": [1, 2, 3]}),
    pd.DataFrame({"a": [None] * 50, "b": [None] * 50}),
    pd.DataFrame({"d": pd.date_range("2025-01-01", periods=10), "v": range(10)}),
])
def test_planner_degenerate_tables(df):
    assert isinstance(plan_findings([TableFrame("files", "t", df, len(df))]), list)


def test_severe_missing_data_ranks_high():
    df = pd.DataFrame({"a": [None] * 40 + list(range(10)), "b": range(50)})
    [f] = plan_findings([TableFrame("files", "t", df, len(df))])
    assert f.kind == "data_quality" and f.importance > 0.5
    assert ground(f"{f.title} {f.text}", [f.metrics, f.evidence], "") == []


def test_headline(findings):
    h, sub = headline_for(findings)
    assert h == findings[0].title and sub.startswith("Here's what else stands out")
    assert all(n in sub for n in ("orders", "customers", "experiment")) and sub.count(",") == 1 and " and " in sub


def test_headline_empty():
    assert headline_for([]) == ("Nothing stands out yet.", "Ask a question to dig in.")


def test_month_trend_without_money_grounds():
    days = pd.date_range("2025-01-01", "2025-03-31")
    units = [3 + (i % 3) + (2 if d.month == 3 else 0) for i, d in enumerate(days)]
    df = pd.DataFrame({"day": days.strftime("%Y-%m-%d"), "units": units})
    [f] = [f for f in plan_findings([TableFrame("files", "shipments", df, len(df))]) if f.kind == "trend"]
    assert f.metrics["period"] == "March 2025" and f.metrics["period_type"] == "month"
    assert "$" not in f.text and f.title.startswith("Units grew")
    assert ground(f"{f.title} {f.text}", [f.metrics, f.evidence], "") == []


# --- review fixes: variant detection, additive measures, sampled tables -----------------------------------


def test_segment_group_column_is_not_an_experiment(sample):
    import numpy as np

    from adsci.briefing.planner import _ab_setup, _roles

    customers = pd.read_csv(sample.dir / "customers.csv")
    rng = np.random.default_rng(0)
    customers["customer_group"] = rng.choice(["retail", "wholesale", "partner"], len(customers), p=[0.5, 0.3, 0.2])
    fs = plan_findings([TableFrame("files", "customers", customers, 0)])
    assert by_kind(fs, "drivers") and not by_kind(fs, "ab_test")
    assert fs[0].kind != "ab_test"
    for name, levels in [("age_group", ["18-24", "25-34", "35+"]), ("risk_group", ["low", "high"]),
                         ("pharmacy", ["x", "y"]), ("farm", ["a", "b"])]:
        df = pd.DataFrame({name: levels * 20, "converted": [0, 1] * (10 * len(levels))})
        assert _ab_setup(df, _roles(df)) is None, name


@pytest.mark.parametrize(("name", "levels", "binned"), [
    ("age_bucket", ["18-34", "35-54", "55+"], "age"),
    ("price_bucket", ["low", "mid", "high"], "monthly_spend"),
])
def test_observational_bucket_is_not_an_experiment(sample, name, levels, binned):
    customers = pd.read_csv(sample.dir / "customers.csv")
    customers[name] = pd.qcut(customers[binned if binned in customers else "tenure_months"].rank(method="first"),
                              len(levels), labels=levels).astype(str)
    fs = plan_findings([TableFrame("files", "customers", customers, 0)])
    assert not by_kind(fs, "ab_test"), [f.title for f in fs]
    assert by_kind(fs, "drivers")
    assert not fs[0].title.startswith("Variant")


@pytest.mark.parametrize(("name", "levels"), [
    ("tier_arm", ["A", "B", "C"]), ("variation", ["a", "b", "c", "d"]), ("bucket", ["A", "B", "C"]),
    ("group", ["A", "B", "C"]), ("arm", ["gold", "silver"]),
])
def test_weak_variant_names_need_experiment_levels(name, levels):
    from adsci.briefing.planner import _ab_setup, _roles

    df = pd.DataFrame({name: levels * 20, "converted": [0, 1] * (10 * len(levels))})
    assert _ab_setup(df, _roles(df)) is None, name


def test_explicit_variant_allows_more_than_two_letters():
    from adsci.briefing.planner import _ab_setup, _roles

    df = pd.DataFrame({"variant": ["A", "B", "C"] * 20, "converted": [0, 1] * 30})
    assert _ab_setup(df, _roles(df)) == ("variant", "converted")


@pytest.mark.parametrize(("name", "levels"), [
    ("variant", ["A", "B"]), ("test_group", ["control", "treatment"]), ("experimentArm", ["a", "b", "c"]),
    ("group", ["control", "variant_1"]), ("bucket", ["control", "treatment"]), ("ab", ["a", "b"]),
])
def test_experiment_columns_are_detected(name, levels):
    from adsci.briefing.planner import _ab_setup, _roles

    df = pd.DataFrame({name: levels * 20, "converted": [0, 1] * (10 * len(levels)), "spend": range(20 * len(levels))})
    assert _ab_setup(df, _roles(df)) == (name, "converted")


def test_experiment_needs_a_target_like_metric():
    from adsci.briefing.planner import _ab_setup, _roles

    df = pd.DataFrame({"variant": ["A", "B"] * 20, "is_mobile": [0, 1] * 20})
    assert _ab_setup(df, _roles(df)) is None


@pytest.mark.parametrize(("name", "additive"), [
    ("daily_sales", True), ("revenue_generated", True), ("usage", True), ("corporate_sales", True),
    ("weekly_revenue", True), ("revenue", True),
    ("monthly_spend", False), ("unit_price", False), ("conversion_rate", False), ("avg_order_value", False),
    ("avgOrderValue", False), ("customer_age", False),
])
def test_additive_measures(name, additive):
    from adsci.briefing.planner import _is_additive

    assert _is_additive(name) is additive


def test_time_detectors_run_for_daily_sales():
    days = pd.date_range("2023-01-01", "2024-12-31")
    df = pd.DataFrame({"day": days, "daily_sales": [100.0 + (d.year - 2023) * 10 + d.dayofweek for d in days]})
    fs = plan_findings([TableFrame("files", "stores", df, len(df))])
    assert by_kind(fs, "trend")


@pytest.fixture(scope="module")
def sampled_orders(sample):
    orders = pd.read_csv(sample.dir / "orders.csv").head(50_000)
    return plan_findings([TableFrame("db", "orders", orders, 71_630)])


def test_sampled_table_skips_absolute_totals(sampled_orders):
    kinds = {f.kind for f in sampled_orders}
    assert "trend" not in kinds and "anomalies" not in kinds
    assert {"seasonality", "group_difference"} <= kinds


def test_sampled_table_notes_ground(sampled_orders):
    for f in sampled_orders:
        assert "Based on the first 50,000 of 71,630 rows." in f.text, f.id
        assert ground(f"{f.title} {f.text}", [f.metrics, f.evidence], "") == [], f.id
    [g] = [f for f in sampled_orders if f.kind == "group_difference" and f.metrics["group_col"] == "region"]
    assert g.metrics["sample_rows"] == 50_000 and g.metrics["total_rows"] == 71_630


def test_unknown_or_equal_total_rows_is_not_sampled(sample):
    orders = pd.read_csv(sample.dir / "orders.csv")
    from adsci.briefing.planner import _is_sampled

    assert not _is_sampled(TableFrame("files", "orders", orders, 0))
    assert not _is_sampled(TableFrame("files", "orders", orders, len(orders)))
    assert _is_sampled(TableFrame("files", "orders", orders, len(orders) + 1))


def test_sampled_table_data_quality_note():
    df = pd.DataFrame({"a": [None] * 40 + list(range(10)), "b": range(50)})
    [f] = plan_findings([TableFrame("db", "t", df, 1_250_000)])
    assert f.kind == "data_quality" and f.text.endswith("Based on the first 50 of 1,250,000 rows.")
    assert ground(f"{f.title} {f.text}", [f.metrics, f.evidence], "") == []


def test_truncated_table_with_unknown_total_is_sampled(sample):
    from adsci.briefing.planner import _is_sampled

    orders = pd.read_csv(sample.dir / "orders.csv").head(30_000)
    t = TableFrame("db", "orders", orders, 0, truncated=True)
    assert _is_sampled(t)
    fs = plan_findings([t])
    assert fs and not {"trend", "anomalies"} & {f.kind for f in fs}
    for f in fs:
        if f.kind != "data_quality":
            assert f.text.endswith("Based on the first 30,000 rows of a larger table.")
            assert f.metrics["sample_rows"] == 30_000 and "total_rows" not in f.metrics
        assert not ground(f.title, [f.metrics, f.evidence], "") and not ground(f.text, [f.metrics, f.evidence], "")


def test_a_labelled_table_is_named_by_its_label():
    """A combined dataset's frame carries its name; findings say it, while Finding.table stays the view."""
    missing = pd.DataFrame({"a": [None] * 40 + list(range(10)), "b": range(50)})
    frames = [TableFrame("combined", "orders_targets", missing, 50, label="orders + targets"),
              TableFrame("files", "other", missing.copy(), 50)]
    [f] = plan_findings(frames)
    assert f.kind == "data_quality" and "orders + targets: " in f.text and "orders_targets" not in f.text
    assert f.table in {"orders_targets", "other"}
    _, sub = headline_for([f.model_copy(update={"source": "combined", "table": "orders_targets"})],
                          {("combined", "orders_targets"): "orders + targets"})
    assert sub == "Here's what else stands out in your orders + targets."

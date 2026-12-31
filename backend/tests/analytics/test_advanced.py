import numpy as np
import pandas as pd
import pytest

from adsci.analytics.changepoints import detect_changepoints
from adsci.analytics.customers import concentration, rfm_analysis
from adsci.analytics.funnel import funnel
from adsci.analytics.resampling import bootstrap_ci, plan_experiment
from adsci.analytics.survival import survival_analysis


def _exp_survival(n=3000, seed=0):
    rng = np.random.default_rng(seed)
    g = rng.choice(["fast", "slow"], n)
    true_t = rng.exponential(np.where(g == "fast", 10.0, 30.0))
    censor = rng.uniform(0, 40, n)
    return pd.DataFrame({"t": np.minimum(true_t, censor), "e": (true_t <= censor).astype(int), "g": g})


def test_kaplan_meier_recovers_exponential_medians_and_logrank():
    r = survival_analysis(_exp_survival(), "t", "e", "g", covariates=["g"])
    med = {c.group: c.median for c in r.curves}
    assert med["fast"] == pytest.approx(10 * np.log(2), rel=0.12)
    assert med["slow"] == pytest.approx(30 * np.log(2), rel=0.15)
    assert r.logrank_p < 1e-6
    [hr] = r.cox
    # hazard of "slow" vs the reference is 10/30
    ref = r.cox_references["g"]
    true = 1 / 3 if ref == "fast" else 3.0
    assert hr.ci_low < true < hr.ci_high
    for c in r.curves:
        assert all(lo <= s <= hi for lo, s, hi in zip(c.ci_low, c.survival, c.ci_high, strict=True))


def test_survival_rejects_bad_event_column():
    df = _exp_survival().assign(e=lambda d: d.e * 2)
    with pytest.raises(ValueError, match="0/1"):
        survival_analysis(df, "t", "e")


def test_funnel_from_ordered_event_log():
    rows = []
    for u in range(100):
        rows.append((u, "visit", 1))
        if u < 60:
            rows.append((u, "cart", 2))
        if u < 30:
            rows.append((u, "buy", 3))
        if 60 <= u < 70:
            rows.append((u, "buy", 3))  # bought without the cart step: not counted
    log = pd.DataFrame(rows, columns=["user", "event", "ts"])
    log["ts"] = pd.Timestamp("2025-01-01") + pd.to_timedelta(log["ts"], unit="h")
    log["seg"] = np.where(log["user"] % 2 == 0, "even", "odd")
    r = funnel(log, ["visit", "cart", "buy"], entity_col="user", step_col="event", time_col="ts", segment_col="seg")
    assert [s.entities for s in r.steps] == [100, 60, 30]
    assert r.biggest_drop == "buy" and r.overall_conversion == pytest.approx(0.3)
    assert len(r.segments) == 2


def test_funnel_time_order_is_enforced():
    log = pd.DataFrame({"u": [1, 1, 2, 2], "s": ["a", "b", "a", "b"],
                        "t": pd.to_datetime(["2025-01-02", "2025-01-01", "2025-01-01", "2025-01-02"])})
    r = funnel(log, ["a", "b"], entity_col="u", step_col="s", time_col="t")
    assert [s.entities for s in r.steps] == [2, 1]


def test_funnel_wide_columns():
    df = pd.DataFrame({"a": [1] * 10, "b": [1] * 6 + [0] * 4, "c": [1] * 3 + [0] * 3 + [1] * 2 + [0] * 2})
    r = funnel(df, ["a", "b", "c"])
    assert [s.entities for s in r.steps] == [10, 6, 3] and r.warnings


def test_rfm_segments_cover_everyone(orders):
    r = rfm_analysis(orders, "customer_id", "order_date", "revenue")
    assert sum(s.customers for s in r.segments) == r.customers
    assert sum(s.share_of_revenue for s in r.segments) == pytest.approx(1.0)
    champs = next(s for s in r.segments if s.segment == "Champions")
    lost = next(s for s in r.segments if s.segment == "Lost")
    assert champs.avg_monetary > lost.avg_monetary and champs.avg_recency_days < lost.avg_recency_days


def test_concentration_extremes():
    eq = concentration(pd.DataFrame({"v": [5.0] * 100}), "v")
    assert eq.gini == pytest.approx(0.0, abs=1e-9) and eq.top_shares["top 20%"] == pytest.approx(0.2)
    one = concentration(pd.DataFrame({"v": [0.0] * 99 + [100.0]}), "v")
    assert one.gini == pytest.approx(0.99) and one.entities_for_80 == 1
    pareto = concentration(pd.DataFrame({"c": list(range(10)) * 2, "v": [80 / 2] * 2 + [20 / 18] * 18}), "v", "c")
    assert pareto.entities == 10


def test_changepoints_find_planted_shifts():
    rng = np.random.default_rng(1)
    d = pd.date_range("2024-01-01", periods=200, freq="D")
    y = np.r_[rng.normal(100, 5, 80), rng.normal(130, 5, 70), rng.normal(90, 5, 50)]
    r = detect_changepoints(pd.DataFrame({"d": d, "conversion_rate": y}), "d", "conversion_rate")
    assert [c.date for c in r.changes] == ["2024-03-21", "2024-05-30"]
    flat = detect_changepoints(pd.DataFrame({"d": d, "conversion_rate": rng.normal(100, 5, 200)}), "d",
                               "conversion_rate")
    assert flat.changes == []


def test_bootstrap_median_and_ratio_difference():
    rng = np.random.default_rng(2)
    df = pd.DataFrame({"g": ["a"] * 400 + ["b"] * 400, "x": np.r_[rng.exponential(1, 400), rng.exponential(1, 400) + 1],
                       "d": 1.0})
    r = bootstrap_ci(df, "x", "median", group_col="g", groups=["a", "b"])
    assert r.method == "BCa" and r.ci_low < 1.0 < r.ci_high
    rr = bootstrap_ci(df, "x", "ratio", denominator="d", group_col="g", groups=["a", "b"])
    assert rr.ci_low < 1.0 < rr.ci_high  # mean difference is 1


def test_plan_experiment_matches_statsmodels():
    from statsmodels.stats.power import NormalIndPower
    from statsmodels.stats.proportion import proportion_effectsize

    r = plan_experiment(baseline=0.1, mde_rel=0.1, daily_traffic=2000)
    ref = NormalIndPower().solve_power(proportion_effectsize(0.11, 0.1), alpha=0.05, power=0.8)
    assert r.n_per_variant == pytest.approx(ref, rel=0.01)
    assert r.days == pytest.approx(r.n_total / 2000)
    c = plan_experiment(baseline=50, std=10, mde_abs=1)
    assert c.n_per_variant == pytest.approx(2 * (1.959964 + 0.841621) ** 2 * 100, rel=0.01)
    three = plan_experiment(baseline=0.1, mde_rel=0.1, variants=3)
    assert three.n_per_variant > r.n_per_variant


def test_changepoints_do_not_invent_shifts_in_autocorrelated_noise_and_flag_trends():
    rng = np.random.default_rng(3)
    d = pd.date_range("2024-01-01", periods=365, freq="D")
    e = np.zeros(365)
    for i in range(1, 365):
        e[i] = 0.8 * e[i - 1] + rng.normal(0, 3)
    ar = detect_changepoints(pd.DataFrame({"d": d, "conversion_rate": 100 + e}), "d", "conversion_rate")
    assert ar.changes == []
    trend = detect_changepoints(pd.DataFrame({"d": d, "conversion_rate": 100 + 0.2 * np.arange(365)
                                              + rng.normal(0, 5, 365)}), "d", "conversion_rate")
    assert any("steady trend" in w for w in trend.warnings)


def test_rfm_ties_get_equal_scores_and_tz_dates_work():
    df = pd.DataFrame({"c": range(100), "d": pd.Timestamp("2025-01-01", tz="Europe/London"), "v": 10.0})
    r = rfm_analysis(df, "c", "d", "v")
    assert len(r.segments) == 1
    mixed = pd.DataFrame({"c": [1, 2] * 10, "d": ["2025-01-01T00:00:00+01:00", "2025-01-02T00:00:00-05:00"] * 10,
                          "v": 1.0})
    rfm_analysis(mixed.assign(c=range(20)), "c", "d", "v")


def test_cox_handles_collinear_and_separated_covariates():
    df = _exp_survival()
    df["g2"] = df["g"].map({"fast": "x", "slow": "y"})  # duplicates g
    r = survival_analysis(df, "t", "e", covariates=["g", "g2"])
    assert len(r.cox) == 1 and any("duplicate" in w for w in r.warnings)
    df["never"] = np.where(df["e"] == 1, "a", "b")  # separates events completely
    r = survival_analysis(df, "t", "e", covariates=["never"])
    assert r.cox[0].unstable and r.cox[0].ci_low is None
    import json

    json.dumps(r.model_dump(), allow_nan=False)


def test_survival_curves_ignore_covariate_missingness():
    df = _exp_survival()
    df["x"] = np.where(np.arange(len(df)) % 3 == 0, np.nan, 1.0) * np.random.default_rng(0).normal(size=len(df))
    a = survival_analysis(df, "t", "e", "g")
    b = survival_analysis(df, "t", "e", "g", covariates=["x"])
    assert [c.n for c in a.curves] == [c.n for c in b.curves]


def test_wide_funnel_merges_entity_rows():
    df = pd.DataFrame({"u": [1, 1, 2], "a": [1, 1, 1], "b": [0, 1, 0]})
    assert [s.entities for s in funnel(df, ["a", "b"], entity_col="u").steps] == [2, 1]


def test_bootstrap_needs_explicit_groups_when_more_than_two_and_ratio_memory_is_bounded():
    df = pd.DataFrame({"g": list("abc") * 50, "x": np.arange(150.0), "d": 1.0})
    with pytest.raises(ValueError, match="pass groups"):
        bootstrap_ci(df, "x", "median", group_col="g")
    big = pd.DataFrame({"x": np.random.default_rng(4).exponential(1, 200_000), "d": 1.0})
    import tracemalloc

    tracemalloc.start()
    bootstrap_ci(big, "x", "ratio", denominator="d", n_resamples=500)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 300e6
    with pytest.raises(ValueError, match="is 0"):
        bootstrap_ci(big.assign(d=0.0), "x", "ratio", denominator="d", n_resamples=50)


def test_planner_edge_cases():
    r = plan_experiment(baseline=0.0, std=1.0, mde_abs=0.1, metric_kind="continuous")
    assert r.sensitivity == [] and r.n_per_variant > 0
    with pytest.raises(ValueError, match="alpha"):
        plan_experiment(baseline=0.1, mde_rel=0.1, alpha=0.0)

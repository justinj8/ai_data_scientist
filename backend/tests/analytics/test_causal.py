import numpy as np
import pandas as pd
import pytest

from adsci.analytics.causal import diff_in_diff, interrupted_time_series, propensity_weighting


def panel(seed=1, effect=5.0, diverge=0.0, months=24, stores=200):
    """Stores observed monthly; the first half are treated from month 12 with a true effect of ``effect``."""
    rng = np.random.default_rng(seed)
    rows = []
    for s in range(stores):
        treated = s < stores // 2
        base = rng.normal(50, 5)
        for m in range(months):
            y = (base + 0.5 * m + (3 if treated else 0) + (diverge * m if treated else 0)
                 + (effect if treated and m >= months // 2 else 0) + rng.normal(0, 2))
            rows.append((s, "A" if treated else "B", pd.Timestamp("2024-01-01") + pd.DateOffset(months=m), y))
    return pd.DataFrame(rows, columns=["store", "arm", "month", "sales"])


def test_did_recovers_the_effect_and_passes_parallel_trends():
    r = diff_in_diff(panel(seed=2), "sales", "arm", "month", "2025-01-01", treated_value="A", unit_col="store")
    assert r.ci_low < 5 < r.ci_high and abs(r.effect - 5) < 0.3
    assert r.p_value < 0.001 and r.pretrend_p is not None and r.pretrend_p > 0.05
    assert r.pre_periods == 12 and len(r.periods) == 24 and "clustered by store" in r.se_kind
    assert {(c.group, c.period) for c in r.cells} == {("treated", "before"), ("treated", "after"),
                                                      ("comparison", "before"), ("comparison", "after")}
    assert "parallel" in r.interpretation
    assert not any("Parallel trends look doubtful" in w for w in r.warnings)


def test_did_flags_diverging_pre_trends():
    r = diff_in_diff(panel(seed=2, diverge=0.4), "sales", "arm", "month", "2025-01-01", treated_value="A",
                     unit_col="store")
    assert r.pretrend_p < 0.05
    assert any("Parallel trends look doubtful" in w for w in r.warnings)


def test_did_without_units_warns_and_needs_all_four_cells():
    df = panel(seed=2)
    r = diff_in_diff(df, "sales", "arm", "month", "2025-01-01", treated_value="A")
    assert r.se_kind == "robust (HC3)" and any("pass unit_col" in w for w in r.warnings)
    with pytest.raises(ValueError, match="needs all four"):
        diff_in_diff(df, "sales", "arm", "month", "2030-01-01", treated_value="A")
    with pytest.raises(ValueError, match="say which value"):
        diff_in_diff(df.assign(arm=df["store"] % 3), "sales", "arm", "month", "2025-01-01")


def confounded(seed=0, n=5000, effect=2.0):
    rng = np.random.default_rng(seed)
    age = rng.normal(40, 10, n)
    seg = rng.choice(["x", "y", "z"], n)
    p = 1 / (1 + np.exp(-(age - 40) / 8 - (seg == "z") * 0.8))
    t = rng.random(n) < p
    y = 10 + 0.3 * age + effect * t + (seg == "z") * 3 + rng.normal(0, 2, n)
    return pd.DataFrame({"age": age, "seg": seg, "treated": t, "spend": y})


def test_propensity_removes_confounding():
    d = confounded()
    r = propensity_weighting(d, "spend", "treated", ["age", "seg"])
    assert r.naive_diff > 4  # confounded: the raw gap is more than double the truth
    assert r.ci_low < 2 < r.ci_high and abs(r.effect - 2) < 0.25
    assert abs(r.ipw_effect - 2) < 0.5
    age = next(b for b in r.balance if b.covariate == "age")
    assert abs(age.smd_before) > 0.5 and abs(age.smd_after) < 0.1
    assert set(r.propensity_hist) == {"treated", "comparison"}
    assert "confounder that wasn't measured" in r.interpretation


def test_propensity_att_and_string_treatment():
    d = confounded().assign(group=lambda x: np.where(x["treated"], "member", "guest"))
    r = propensity_weighting(d, "spend", "group", ["age", "seg"], treated_value="member", estimand="att")
    assert r.estimand == "att" and r.ci_low < 2 < r.ci_high


def test_propensity_needs_covariates_and_two_groups():
    d = confounded()
    with pytest.raises(ValueError, match="covariates"):
        propensity_weighting(d, "spend", "treated", [])
    with pytest.raises(ValueError, match="can't also be covariates"):
        propensity_weighting(d, "spend", "treated", ["treated"])
    with pytest.raises(ValueError, match="Too few rows"):
        propensity_weighting(d.assign(treated=False).iloc[:100].assign(treated=[True] * 5 + [False] * 95),
                             "spend", "treated", ["age"])


def test_propensity_flags_weak_overlap():
    rng = np.random.default_rng(2)
    n = 3000
    x = rng.normal(0, 1, n)
    t = rng.random(n) < 1 / (1 + np.exp(-4 * x))
    d = pd.DataFrame({"x": x, "t": t, "y": x + t + rng.normal(0, 1, n)})
    r = propensity_weighting(d, "y", "t", ["x"])
    assert any("Weak overlap" in w for w in r.warnings) or r.n_trimmed > 0


def daily(seed=0, jump=20.0, when="2024-07-01"):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2024-01-01", "2024-12-31", freq="D")
    v = (100 + 0.05 * np.arange(len(idx)) + 10 * (idx.day_of_week >= 5) + rng.normal(0, 3, len(idx))
         + jump * (idx >= pd.Timestamp(when)))
    return pd.DataFrame({"date": idx, "revenue": v})


def test_its_finds_the_level_change_and_passes_the_placebo():
    r = interrupted_time_series(daily(), "date", "revenue", "2024-07-01")
    assert r.freq == "D" and r.agg == "sum" and r.seasonal == "weekday"
    assert r.level_ci[0] < 20 < r.level_ci[1] and r.level_p < 0.001
    assert abs(r.slope_change) < 0.05
    assert r.placebo_p is not None and r.placebo_p > 0.05
    post = len(pd.date_range("2024-07-01", "2024-12-31"))
    assert r.post_periods == post and r.cumulative_ci[0] < 20 * post < r.cumulative_ci[1] * 1.05
    assert all(s[3] is None for s in r.series[: r.pre_periods]) and r.series[-1][3] is not None


def test_its_no_effect_is_not_significant():
    r = interrupted_time_series(daily(jump=0.0), "date", "revenue", "2024-07-01")
    assert r.level_p > 0.05


def test_its_needs_enough_periods():
    with pytest.raises(ValueError, match="at least 4 periods before"):
        interrupted_time_series(daily(), "date", "revenue", "2024-01-02")

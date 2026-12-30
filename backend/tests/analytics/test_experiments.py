import numpy as np
import pandas as pd
import pytest

from adsci.analytics import ab_test


def test_planted_ab(experiment, truth):
    r = ab_test(experiment, "variant", "converted")
    [b] = r.variants
    assert r.metric_kind == "binary" and r.control == "A" and b.variant == "B"
    assert b.abs_lift_ci[0] < truth["ab_true_lift_abs"] < b.abs_lift_ci[1]
    assert b.p_value < 0.05 and b.significant and not r.srm_detected and 0 < r.mde_abs < 0.015


def test_srm_detected():
    df = pd.DataFrame({"v": ["A"] * 6000 + ["B"] * 4000, "y": [0, 1] * 5000})
    r = ab_test(df, "v", "y")
    assert r.srm_detected and any("sample ratio" in n.lower() for n in r.notes)


def test_continuous_and_holm():
    rng = np.random.default_rng(3)  # seed 0 happens to give arm c a chance p=0.033
    df = pd.DataFrame({
        "v": np.repeat(["control", "b", "c"], 3000),
        "y": np.r_[rng.normal(10, 2, 3000), rng.normal(10.3, 2, 3000), rng.normal(10, 2, 3000)],
    })
    r = ab_test(df, "v", "y")
    assert r.metric_kind == "continuous" and r.control == "control"
    assert all(v.p_adjusted >= v.p_value for v in r.variants)
    assert {v.variant: v.significant for v in r.variants} == {"b": True, "c": False}


def test_too_many_variants():
    with pytest.raises(ValueError, match="2 to 4 variants"):
        ab_test(pd.DataFrame({"v": list("abcde"), "y": [1, 0, 1, 0, 1]}), "v", "y")


def test_single_variant_rejected():
    with pytest.raises(ValueError, match="2 to 4 variants"):
        ab_test(pd.DataFrame({"v": ["a"] * 4, "y": [1, 0, 1, 0]}), "v", "y")


def test_default_control_is_most_frequent_and_explicit_control():
    df = pd.DataFrame({"v": ["x"] * 300 + ["y"] * 200, "m": [0, 1] * 250})
    assert ab_test(df, "v", "m").control == "x"
    assert ab_test(df, "v", "m", control="y").control == "y"
    with pytest.raises(ValueError):
        ab_test(df, "v", "m", control="nope")


def test_planned_uneven_split_is_not_an_srm():
    df = pd.DataFrame({"v": ["A"] * 9000 + ["B"] * 1000, "y": [0, 1] * 5000})
    assert ab_test(df, "v", "y").srm_detected  # against an equal split it is
    r = ab_test(df, "v", "y", expected_split={"A": 90, "B": 10})
    assert not r.srm_detected and r.expected_split == {"A": 0.9, "B": 0.1}
    with pytest.raises(ValueError, match="every variant"):
        ab_test(df, "v", "y", expected_split={"A": 0.9})


def test_relative_lift_ci_is_wider_than_scaling_the_absolute_ci():
    rng = np.random.default_rng(8)
    df = pd.DataFrame({"v": np.repeat(["control", "t"], 2000),
                       "y": np.r_[rng.normal(10, 3, 2000), rng.normal(10.5, 3, 2000)]})
    r = ab_test(df, "v", "y")
    [t] = r.variants
    lo, hi = t.rel_lift_ci
    assert lo < t.rel_lift < hi
    naive = (t.abs_lift_ci[1] - t.abs_lift_ci[0]) / r.control_mean
    assert hi - lo >= naive * 0.99  # the control's own noise widens the ratio's interval
    assert r.control_ci[0] < r.control_mean < r.control_ci[1]


def test_cuped_shrinks_variance_and_keeps_the_lift():
    rng = np.random.default_rng(9)
    n = 4000
    pre = rng.normal(100, 20, 2 * n)
    arm = np.repeat(["control", "t"], n)
    post = pre * 0.9 + rng.normal(0, 8, 2 * n) + np.where(arm == "t", 2.0, 0.0)
    df = pd.DataFrame({"v": arm, "y": post, "pre": pre})
    plain, cuped = ab_test(df, "v", "y"), ab_test(df, "v", "y", covariate_col="pre")
    [p], [c] = plain.variants, cuped.variants
    assert cuped.cuped and cuped.variance_reduction > 0.7
    assert c.abs_lift_ci[0] < 2.0 < c.abs_lift_ci[1]
    assert (c.abs_lift_ci[1] - c.abs_lift_ci[0]) < 0.6 * (p.abs_lift_ci[1] - p.abs_lift_ci[0])
    assert cuped.mde_abs < plain.mde_abs


def test_no_observed_power_in_the_readout():
    df = pd.DataFrame({"v": ["A"] * 500 + ["B"] * 500, "y": [0, 1] * 500})
    r = ab_test(df, "v", "y")
    assert not hasattr(r, "power") and r.mde_rel is not None
    assert any("not evidence of no effect" in n for n in r.notes)

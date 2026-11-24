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

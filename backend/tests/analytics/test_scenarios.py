import numpy as np
import pandas as pd
import pytest

from adsci.analytics import WhatIfResult, what_if


def test_linear_planted_delta():
    rng = np.random.default_rng(1)
    x = rng.normal(0, 1, 3000)
    df = pd.DataFrame({"x": x, "z": rng.normal(0, 1, 3000), "y": 3 * x + rng.normal(0, 0.5, 3000)})
    r = what_if(df, "y", {"x": {"add": 1}})
    assert isinstance(r, WhatIfResult)
    assert abs(r.delta - 3) < 0.6 and r.delta_ci[0] <= r.delta <= r.delta_ci[1]  # linear model: identical per-row shifts, CI collapses to a point
    assert r.caveat == "Model prediction, not a causal estimate."
    assert r.task == "regression" and r.n_rows == 3000
    assert r.scenario_mean == pytest.approx(r.baseline_mean + r.delta)


def test_churn_direction(customers):
    r = what_if(customers, "churned", {"last_login_days": {"multiply": 0.5}})
    assert r.task == "classification"
    assert r.scenario_mean < r.baseline_mean
    assert 0 <= r.baseline_mean <= 1 and 0 <= r.scenario_mean <= 1


def test_set_on_categorical(customers):
    r = what_if(customers, "churned", {"plan": {"set": "pro"}})
    assert r.changes == {"plan": {"set": "pro"}}


@pytest.fixture
def small():
    rng = np.random.default_rng(2)
    n = 400
    x = rng.normal(0, 1, n)
    return pd.DataFrame({"x": x, "cat": rng.choice(["a", "b"], n), "y": 2 * x + rng.normal(0, 0.5, n)})


@pytest.mark.parametrize(
    "changes,msg",
    [
        ({"nope": {"set": 1}}, "Unknown feature"),
        ({"y": {"set": 1}}, "target"),
        ({"cat": {"add": 1}}, "numeric"),
        ({"x": {"add": 1, "multiply": 2}}, "exactly one operation"),
    ],
)
def test_bad_changes(small, changes, msg):
    with pytest.raises(ValueError, match=msg):
        what_if(small, "y", changes)


def test_unknown_feature_lists_valid(small):
    with pytest.raises(ValueError, match="x"):
        what_if(small, "y", {"nope": {"set": 1}})

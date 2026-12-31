import numpy as np
import pandas as pd
import pytest

from adsci.analytics.modeling import train_and_evaluate


@pytest.fixture(scope="module")
def churn_report(customers):
    df = customers.assign(leak=customers["churned"].astype(float))
    return train_and_evaluate(df, "churned", seed=0)


def test_churn_beats_baseline(churn_report):
    r = churn_report
    assert r.task == "classification" and r.primary_metric == "roc_auc"
    best = next(m for m in r.models if m.name == r.best_model)
    assert best.test["roc_auc"] > r.baseline["roc_auc"] + 0.15
    assert {m.name for m in r.models} == {"baseline", "linear", "gradient_boosting"}
    assert set(best.cv_mean) == set(best.cv_std) and "f1" in best.cv_mean


def test_churn_importances_match_planted_drivers(churn_report, truth):
    top2 = {i.feature for i in churn_report.importances[:2]}
    assert top2 & set(truth["churn_top_drivers"][:2])


def test_ids_and_leakage_dropped(churn_report):
    dropped = dict(churn_report.dropped_features)
    assert "customer_id" in dropped and "leak" in dropped
    assert "leak" not in churn_report.features_used


def test_regression_revenue(orders):
    df = orders.sample(20000, random_state=0)
    r = train_and_evaluate(df, "revenue", features=["units", "unit_price", "discount"], seed=0)
    assert r.task == "regression" and r.primary_metric == "r2"
    best = next(m for m in r.models if m.name == r.best_model)
    assert best.test["r2"] > 0.9 and {"rmse", "mae"} <= set(best.test)


def test_deterministic(customers):
    df = customers.sample(1500, random_state=1)
    a = train_and_evaluate(df, "churned", seed=3)
    b = train_and_evaluate(df, "churned", seed=3)
    assert a.model_dump() == b.model_dump()


def test_class_imbalance_warning(customers):
    df = customers.assign(rare=(customers.index % 25 == 0))
    r = train_and_evaluate(df.drop(columns=["churned"]), "rare", seed=0)
    assert any("imbalance" in w.lower() for w in r.warnings)


def test_importances_pinned_to_v1_values(customers):
    """Values from the pre-refactor commit; fit_best must not change what train_and_evaluate reports."""
    r = train_and_evaluate(customers, "churned")
    assert r.best_model == "linear"
    got = {i.feature: i.importance for i in r.importances}
    want = {"last_login_days": 0.224572, "support_tickets": 0.054552, "tenure_months": 0.024853,
            "plan": 0.021186, "nps": 0.019003, "monthly_spend": 0.000471, "region": -0.00013}
    for k, v in want.items():
        assert got[k] == pytest.approx(v, abs=1e-5)


def test_refit_all_does_not_mutate_report_pipelines(customers):
    from adsci.analytics.modeling import fit_best

    fm = fit_best(customers, "churned", refit_all=True)
    assert fm.pipeline is not fm.detail["fitted"][fm.model_name]
    assert fm.pipeline.named_steps["model"] is not fm.detail["fitted"][fm.model_name].named_steps["model"]


def test_float_zero_one_target_is_classification():
    from adsci.analytics.modeling import _infer_task

    assert _infer_task(pd.Series([0.0, 1.0, 1.0, 0.0, None])) == "classification"
    assert _infer_task(pd.Series([0.5, 1.25, 3.0, 2.0])) == "regression"
    assert _infer_task(pd.Series(np.arange(100, dtype=float))) == "regression"


def _dated_frame(n=1500, seed=12):
    rng = np.random.default_rng(seed)
    when = pd.Timestamp("2022-01-01") + pd.to_timedelta(rng.integers(0, 3 * 365, n), unit="D")
    x = rng.normal(size=n)
    # y depends on x and rises with the month (a seasonal pattern only date features can capture)
    y = 2 * x + 3 * (when.month.to_numpy() >= 7) + rng.normal(0, 0.5, n)
    return pd.DataFrame({"when": when, "x": x, "y": y})


def test_dates_become_features():
    r = train_and_evaluate(_dated_frame(), "y", perm_repeats=3)
    assert {"when__month", "when__days"} <= set(r.features_used)
    assert ("when", "datetime; expanded into date features") in r.dropped_features
    assert r.importances[0].feature in {"x", "when__month"}
    assert any("pass time_col" in w for w in r.warnings)


def test_time_split_tests_on_the_latest_rows():
    df = _dated_frame()
    r = train_and_evaluate(df, "y", time_col="when", perm_repeats=3)
    assert r.split == "time" and r.n_test == 300
    assert any(w.startswith("Time-based split") for w in r.warnings)
    with pytest.raises(ValueError, match="time_col"):
        train_and_evaluate(df.assign(when="x"), "y", time_col="when")


def test_effects_give_the_direction_of_top_features():
    rng = np.random.default_rng(13)
    n = 2000
    df = pd.DataFrame({"up": rng.normal(size=n), "down": rng.normal(size=n), "noise": rng.normal(size=n)})
    df["y"] = 3 * df["up"] - 2 * df["down"] + rng.normal(0, 0.3, n)
    r = train_and_evaluate(df, "y", perm_repeats=3)
    fx = {e.feature: e.direction for e in r.effects}
    assert fx["up"] == "increases" and fx["down"] == "decreases"


def test_classification_reports_confusion_and_diagnostics(customers):
    r = train_and_evaluate(customers, "churned", perm_repeats=2)
    cm = r.confusion
    assert len(cm["labels"]) == 2 and sum(map(sum, cm["matrix"])) == r.n_test
    assert {"precision", "recall", "brier"} <= set(r.diagnostics) and 0 <= r.diagnostics["brier"] <= 0.25

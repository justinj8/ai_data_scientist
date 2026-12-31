import numpy as np
import pandas as pd
import pytest

from adsci.analytics.anomalies import detect_anomalies
from adsci.analytics.forecasting import forecast_series
from adsci.analytics.segmentation import segment

CHURN_FEATURES = ["tenure_months", "monthly_spend", "support_tickets", "last_login_days", "nps"]


@pytest.fixture(scope="module")
def daily(orders):
    return orders.groupby("order_date", as_index=False)["revenue"].sum()


@pytest.fixture(scope="module")
def fc(daily):
    return forecast_series(daily, "order_date", "revenue", horizon=30)


def test_forecast_beats_seasonal_naive(fc):
    assert fc.freq == "D" and fc.seasonal_period == 7
    assert fc.backtest.mape < fc.backtest.naive_mape
    assert len(fc.forecast) == 30
    assert all(p.lower <= p.value <= p.upper for p in fc.forecast)
    assert fc.forecast[0].date == "2026-01-01"


def test_forecast_needs_enough_history(daily):
    with pytest.raises(ValueError, match="history"):
        forecast_series(daily.head(40), "order_date", "revenue", horizon=30)


def test_time_series_anomalies_include_planted_days(daily, truth):
    r = detect_anomalies(daily, date_col="order_date", value_col="revenue")
    found = {a.index_or_date for a in r.anomalies}
    assert set(truth["anomaly_spike_dates"]) <= found
    assert set(truth["outage_dates"]) <= found
    assert r.method == "robust_zscore"
    assert len(found) < 40  # not flagging everything


def test_tabular_anomalies(customers):
    r = detect_anomalies(customers, columns=CHURN_FEATURES, contamination=0.01)
    assert r.method == "isolation_forest" and len(r.anomalies) == 50
    assert all(a.top_features for a in r.anomalies)


def test_segmentation_recovers_planted_clusters():
    from sklearn.datasets import make_blobs

    X, _ = make_blobs(n_samples=1500, centers=3, n_features=4, cluster_std=1.0, random_state=0)
    df = pd.DataFrame(X, columns=list("abcd"))
    r = segment(df, list("abcd"), seed=0)
    assert r.k == 3 and r.silhouette > 0.5 and not r.warnings
    assert sum(p.size for p in r.profiles) == 1500 and all(p.distinguishing for p in r.profiles)
    assert segment(df, list("abcd"), seed=0).model_dump() == r.model_dump()


def test_segmentation_warns_on_weak_structure(customers):
    r = segment(customers, CHURN_FEATURES, seed=0)
    assert 2 <= r.k <= 8 and sum(p.size for p in r.profiles) == len(customers)
    assert r.silhouette < 0.25 and any("weak" in w.lower() for w in r.warnings)
    assert "monthly_spend" in r.log_transformed


def test_segmentation_fixed_k(customers):
    assert segment(customers, CHURN_FEATURES, k=3).k == 3


def test_monthly_frequency_inferred():
    s = pd.DataFrame({"m": pd.date_range("2018-01-01", periods=72, freq="MS"),
                      "v": [100 + (i % 12) * 5 + i for i in range(72)]})
    r = forecast_series(s, "m", "v", horizon=6)
    assert r.freq in {"MS", "M"} and r.seasonal_period == 12


def test_partial_final_period_is_dropped_with_warning(orders):
    cut = orders[orders["order_date"] <= "2025-11-05"]
    daily = cut.groupby("order_date", as_index=False)["revenue"].sum()
    r = forecast_series(daily, "order_date", "revenue", horizon=3, freq="MS")
    assert r.history[-1].date == "2025-10-01"
    assert r.forecast[0].date == "2025-11-01"
    assert any("incomplete" in w.lower() for w in r.warnings)
    assert min(p.value for p in r.forecast) > 250_000  # not dragged down by a 5-day "month"


def test_anomalies_on_raw_event_timestamps_bucket_by_day():
    """Transactions at arbitrary times must be summed per day, not aligned to an exact-timestamp grid."""
    rng = np.random.default_rng(0)
    ts = pd.Timestamp("2025-01-01") + pd.to_timedelta(rng.uniform(0, 90 * 86400, 5000), unit="s")
    df = pd.DataFrame({"t": ts, "revenue": rng.gamma(2, 20, 5000)})
    r = detect_anomalies(df, date_col="t", value_col="revenue")
    assert 85 <= r.n_checked <= 90 and len(r.anomalies) <= 2


def test_anomalies_with_a_duplicate_timestamp_keep_the_series_frequency():
    rng = np.random.default_rng(1)
    dates = list(pd.date_range("2020-01-01", periods=60, freq="MS")) + [pd.Timestamp("2020-03-01")]
    df = pd.DataFrame({"t": dates, "revenue": rng.normal(100, 5, 61)})
    r = detect_anomalies(df, date_col="t", value_col="revenue")
    assert r.n_checked == 60  # monthly, not ~1,800 zero-filled days


def test_segment_skips_unusable_columns_with_a_note():
    rng = np.random.default_rng(10)
    df = pd.DataFrame({
        "a": np.r_[rng.normal(0, 1, 300), rng.normal(6, 1, 300)], "b": rng.normal(size=600),
        "name": ["x"] * 600, "empty": np.nan, "const": 1.0,
    })
    r = segment(df, ["a", "b", "name", "empty", "const"])
    assert r.features == ["a", "b"] and r.k == 2
    assert dict(r.dropped_features) == {"name": "not numeric; encode it or segment within each of its values",
                                        "empty": "all values missing", "const": "constant"}
    with pytest.raises(ValueError, match="No usable numeric features"):
        segment(df, ["name", "empty"])


def test_segment_large_table_chooses_k_on_a_sample():
    rng = np.random.default_rng(11)
    n = 60_000
    centers = np.repeat([[0, 0], [8, 0], [4, 8]], n // 3, axis=0)
    pts = centers + rng.normal(size=(n, 2))
    df = pd.DataFrame({"a": pts[:, 0], "b": pts[:, 1]})
    r = segment(df, ["a", "b"])
    assert r.k == 3 and sum(p.size for p in r.profiles) == n and len(r.labels) == n
    assert any("random sample" in w for w in r.warnings)

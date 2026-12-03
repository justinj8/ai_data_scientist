import numpy as np
import pandas as pd
import pytest

from adsci.analytics import CohortResult, cohort_retention


def test_planted_triangle():
    rows = (
        [(u, "2025-01-05") for u in range(100)]
        + [(u, "2025-02-07") for u in range(50)]
        + [(u, "2025-03-09") for u in range(25)]
    )
    r = cohort_retention(pd.DataFrame(rows, columns=["id", "d"]), "id", "d")
    assert isinstance(r, CohortResult)
    assert r.cohorts == ["2025-01"] and r.matrix[0][:3] == [100.0, 50.0, 25.0] and r.sizes == [100]
    assert r.mean_curve == [100.0, 50.0, 25.0] and not r.truncated


def test_unobserved_is_none_and_cap():
    days = pd.date_range("2023-01-01", periods=30 * 30, freq="D")
    df = pd.DataFrame({"id": np.arange(len(days)) % 400, "d": days})
    r = cohort_retention(df, "id", "d")
    assert len(r.cohorts) <= 24 and len(r.periods) <= 24 and r.truncated
    assert r.matrix[-1][-1] is None


def test_on_orders(orders):
    r = cohort_retention(orders, "customer_id", "order_date")
    assert r.cohorts and all(row[0] == 100.0 for row in r.matrix)
    assert r.mean_curve[0] == 100.0


def test_weighted_mean_and_triangle_none():
    rows = (
        [(u, "2025-01-05") for u in range(100)]
        + [(u, "2025-02-07") for u in range(50)]
        + [(u, "2025-02-09") for u in range(100, 120)]  # new cohort Feb: 20 users
        + [(u, "2025-03-01") for u in range(100, 105)]
    )
    r = cohort_retention(pd.DataFrame(rows, columns=["id", "d"]), "id", "d")
    assert r.cohorts == ["2025-01", "2025-02"] and r.sizes == [100, 20]
    assert r.matrix[1] == [100.0, 25.0, None]
    assert r.matrix[0] == [100.0, 50.0, 0.0]
    # offset 1 observed by both cohorts: size-weighted (50 + 5) / 120 = 45.83 (unweighted would be 37.5)
    assert r.mean_curve == [100.0, 45.83, 0.0]


def test_weekly_and_quarterly_labels_and_bad_freq():
    df = pd.DataFrame({"id": [1, 1, 2], "d": pd.to_datetime(["2025-01-06", "2025-01-14", "2025-04-02"])})
    assert cohort_retention(df, "id", "d", freq="W").cohorts == ["2025-W02", "2025-W14"]
    assert cohort_retention(df, "id", "d", freq="Q").cohorts == ["2025-Q1", "2025-Q2"]
    with pytest.raises(ValueError):
        cohort_retention(df, "id", "d", freq="D")


def test_nulls_dropped_and_empty():
    df = pd.DataFrame({"id": [1, None, 2], "d": ["2025-01-01", "2025-01-02", None]})
    r = cohort_retention(df, "id", "d")
    assert r.sizes == [1]
    assert cohort_retention(df.iloc[0:0], "id", "d").cohorts == []


def test_more_than_max_cohorts_keeps_most_recent():
    dates = pd.date_range("2022-01-01", periods=30, freq="MS") + pd.Timedelta(days=14)
    df = pd.DataFrame({"id": range(30), "d": dates})
    r = cohort_retention(df, "id", "d")
    assert len(r.cohorts) == 24 and r.truncated
    assert r.cohorts[-1] == "2024-06" and r.cohorts[0] == "2022-07"

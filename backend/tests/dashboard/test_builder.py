import json

import numpy as np
import pandas as pd
import pytest

from adsci.dashboard.builder import DashboardError, DashboardQuery, build, prepare


@pytest.fixture(scope="module")
def orders():
    rng = np.random.default_rng(0)
    n = 3_000
    dates = pd.date_range("2024-01-01", "2024-12-31", freq="D")
    return pd.DataFrame({
        "order_id": np.arange(1, n + 1),
        "order_date": rng.choice(dates, n).astype("datetime64[ns]").astype(str),  # ISO text, as CSV gives it
        "customer_id": rng.integers(1, 400, n),
        "region": rng.choice(["North", "South", "East", "West"], n, p=[0.4, 0.3, 0.2, 0.1]),
        "channel": rng.choice(["web", "app", "store"], n),
        "units": rng.integers(1, 6, n),
        "revenue": rng.gamma(2.0, 30.0, n).round(2),
        "promo": rng.choice([True, False], n),
    })


@pytest.fixture(scope="module")
def prepared(orders):
    return prepare(orders)


def _dump(out):
    json.dumps(out, allow_nan=False)  # every number finite or null
    return out


def test_roles(prepared):
    assert prepared.measure == "revenue"
    assert prepared.dates == ["order_date"]
    assert "order_id" in prepared.ids and "customer_id" in prepared.ids
    assert prepared.categoricals[:2] == ["promo", "channel"] or set(prepared.categoricals) >= {"region", "channel"}
    assert "revenue" in prepared.numerics and "units" in prepared.numerics


def test_automatic_dashboard(prepared, orders):
    out = _dump(build(prepared, DashboardQuery()))
    assert out["measure"] == "revenue" and out["agg"] == "sum" and out["format"] == "money"
    assert out["rows"] == len(orders) and out["grain"] == "week"
    kpis = {k["id"]: k for k in out["kpis"]}
    assert kpis["measure"]["label"] == "Total revenue"
    assert kpis["measure"]["value"] == pytest.approx(orders.revenue.sum(), rel=1e-5)
    assert kpis["rows"]["value"] == len(orders) and kpis["rows"]["spark"]
    assert kpis["distinct:customer_id"]["label"] == "Customers"
    assert kpis["sum:units"]["value"] == orders.units.sum()
    # The trend covers every week of the year, in order.
    pts = out["trend"]["series"][0]["points"]
    assert pts[0][0] == "2024-01-01" and len(pts) == 53
    assert sum(v for _, v in pts) == pytest.approx(orders.revenue.sum(), rel=1e-5)
    region = next(b for b in out["breakdowns"] if b["column"] == "region")
    assert [b["label"] for b in region["bars"]][0] == "North"
    assert sum(b["share"] for b in region["bars"]) == pytest.approx(1, abs=1e-3)
    units = next(d for d in out["distributions"] if d["column"] == "units")
    assert [b["lo"] for b in units["bins"]] == [0.5, 1.5, 2.5, 3.5, 4.5]  # one bar per value
    assert out["correlation"]["columns"] == ["units", "revenue"]
    assert out["scatter"]["x"] in ("units", "revenue") and out["scatter"]["color"]
    assert out["pivot"]["kind"] == "categories" and len(out["pivot"]["matrix"]) >= 2
    assert out["quality"]["duplicates"] == 0 and out["quality"]["columns"] == 8


def test_filters_cross_filter(prepared, orders):
    q = DashboardQuery(filters=[{"column": "region", "values": ["North", "East"]}])
    out = _dump(build(prepared, q))
    want = orders[orders.region.isin(["North", "East"])]
    assert out["rows"] == len(want)
    # The filtered column's own chart still shows every level, with the chosen ones marked.
    region = next(b for b in out["breakdowns"] if b["column"] == "region")
    assert len(region["bars"]) == 4 and region["selected"] == ["North", "East"]
    channel = next(b for b in out["breakdowns"] if b["column"] == "channel")
    assert sum(b["value"] for b in channel["bars"]) == pytest.approx(want.revenue.sum(), rel=1e-5)
    rows = next(k for k in out["kpis"] if k["id"] == "rows")
    assert rows["of"] == len(orders)


def test_boolean_filter_and_date_range(prepared, orders):
    q = DashboardQuery(filters=[{"column": "promo", "values": [True]}], date_from="2024-03-01", date_to="2024-03-31")
    out = _dump(build(prepared, q))
    d = pd.to_datetime(orders.order_date)
    want = orders[orders.promo & (d >= "2024-03-01") & (d < "2024-04-01")]
    assert out["rows"] == len(want)
    # The trend ignores its own range (the UI shades it) but keeps the other filters.
    total = sum(v for _, v in out["trend"]["series"][0]["points"])
    assert total == pytest.approx(orders[orders.promo].revenue.sum(), rel=1e-5)


def test_measure_agg_grain_split(prepared, orders):
    out = _dump(build(prepared, DashboardQuery(measure="units", agg="mean", grain="month", split="channel")))
    assert out["agg"] == "mean" and out["format"] == "number"
    names = [s["name"] for s in out["trend"]["series"]]
    assert sorted(names) == ["app", "store", "web"] and len(out["trend"]["series"][0]["points"]) == 12
    out = _dump(build(prepared, DashboardQuery(agg="count")))
    assert out["format"] == "count"
    region = next(b for b in out["breakdowns"] if b["column"] == "region")
    assert sum(b["value"] for b in region["bars"]) == len(orders)


def test_bad_queries(prepared):
    with pytest.raises(DashboardError):
        build(prepared, DashboardQuery(filters=[{"column": "nope", "values": ["x"]}]))
    with pytest.raises(DashboardError):
        build(prepared, DashboardQuery(measure="region"))
    with pytest.raises(DashboardError):
        build(prepared, DashboardQuery(split="revenue"))
    with pytest.raises(DashboardError):
        build(prepared, DashboardQuery(date_from="2024-05-01", date_to="2024-04-01"))


def test_filter_to_nothing_is_safe(prepared):
    out = _dump(build(prepared, DashboardQuery(filters=[{"column": "region", "values": ["Atlantis"]}])))
    assert out["rows"] == 0 and out["distributions"] == [] and out["scatter"] is None and out["pivot"] is None
    assert next(k for k in out["kpis"] if k["id"] == "rows")["value"] == 0


def test_tables_without_dates_or_numbers():
    words = prepare(pd.DataFrame({"name": [f"n{i}" for i in range(60)], "kind": ["a", "b", "c"] * 20}))
    out = _dump(build(words, DashboardQuery()))
    assert out["measure"] is None and out["agg"] == "count" and out["trend"] is None
    assert out["correlation"] is None and out["distributions"] == []
    assert out["breakdowns"][0]["column"] == "kind"
    empty = _dump(build(prepare(pd.DataFrame({"x": pd.Series([], dtype=float)})), DashboardQuery()))
    assert empty["rows"] == 0 and empty["trend"] is None


def test_nan_and_inf_stay_json_safe():
    df = pd.DataFrame({
        "day": pd.date_range("2024-01-01", periods=40, freq="D"),
        "score": [np.nan, np.inf, -np.inf, *range(37)],
        "group": ["x", None] * 20,
        "flat": [1.0] * 40,
    })
    _dump(build(prepare(df), DashboardQuery(agg="mean", measure="score")))


def test_calendar_pivot_when_one_category():
    df = pd.DataFrame({"when": pd.date_range("2024-01-01", periods=400, freq="D"), "sales": range(400),
                       "kind": ["a", "b"] * 200})
    out = _dump(build(prepare(df), DashboardQuery()))
    assert out["pivot"]["kind"] == "calendar" and out["pivot"]["rows"][0] == "Mon"
    assert out["pivot"]["cols"][0] == "Jan"


def test_period_columns_read_in_time_order():
    # A text column of months is a timeline, not a ranking: the latest periods, in order.
    months = [f"{y}-{m:02d}" for y in (2023, 2024) for m in range(1, 13)]
    df = pd.DataFrame({
        "month": months * 2,
        "region": ["East"] * 24 + ["West"] * 24,
        "revenue": [float(i % 7 + 1) for i in range(48)],
    })
    p = prepare(df)
    assert p.periods == {"month"}
    assert p.categoricals == ["region", "month"]  # real categories first
    out = build(p, DashboardQuery())
    month = next(b for b in out["breakdowns"] if b["column"] == "month")
    assert month["timeline"] is True
    assert [b["label"] for b in month["bars"]] == months[-10:]
    assert month["other"] is None and month["levels"] == 24
    region = next(b for b in out["breakdowns"] if b["column"] == "region")
    assert region["timeline"] is False
    assert out["pivot"]["cols"] == months[-8:]


def test_kpis_follow_the_date_filter(prepared, orders):
    # A range ending mid-June: the sparkline stops at June (not at December's empty months), and the
    # change compares May with April, the last two full months in the range.
    out = build(prepared, DashboardQuery(grain="month", date_from="2024-02-01", date_to="2024-06-15"))
    kpi = next(k for k in out["kpis"] if k["id"] == "measure")
    d = pd.to_datetime(orders.order_date)
    month = orders.assign(m=d.dt.to_period("M")).groupby("m").revenue.sum()
    june = orders[(d >= "2024-06-01") & (d < "2024-06-16")].revenue.sum()
    assert len(kpi["spark"]) == 5
    assert kpi["spark"][-1] == pytest.approx(june, rel=1e-5)
    may, april = month[pd.Period("2024-05", "M")], month[pd.Period("2024-04", "M")]
    assert kpi["delta"] == pytest.approx((may - april) / april, abs=1e-4)

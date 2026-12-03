"""Match suggestions: ranked key pairs, date-grain alignment and summarize-first hints (pure DataFrames in, models out)."""

from __future__ import annotations

import pandas as pd
import pytest

from adsci.combine.recipe import GroupKey, Measure
from adsci.combine.suggest import Suggestion, SummarizeHint, suggest

from .conftest import SAMPLE_OUT


@pytest.fixture(scope="module")
def orders() -> pd.DataFrame:
    return pd.read_csv(SAMPLE_OUT / "orders.csv", parse_dates=["order_date"])


@pytest.fixture(scope="module")
def customers() -> pd.DataFrame:
    return pd.read_csv(SAMPLE_OUT / "customers.csv", parse_dates=["signup_date"])


@pytest.fixture(scope="module")
def experiment() -> pd.DataFrame:
    return pd.read_csv(SAMPLE_OUT / "experiment.csv", parse_dates=["assigned_at"])


@pytest.fixture(scope="module")
def targets() -> pd.DataFrame:
    return pd.read_excel(SAMPLE_OUT / "retail_workbook.xlsx", sheet_name="Targets")


def test_customer_id_ranks_first(orders, customers):
    s, _ = suggest(orders, customers)
    assert (s[0].left, s[0].right) == ("customer_id", "customer_id")
    assert s[0].overlap > 0.9 and s[0].left_bucket is None
    assert [x.score for x in s] == sorted((x.score for x in s), reverse=True)


def test_month_alignment_and_summarize_hint(orders, targets):
    s, hint = suggest(orders, targets)
    assert any(x.left == "order_date" and x.right == "month" and x.left_bucket == "month" for x in s[:2])
    assert hint and hint.side == "left" and {g.column for g in hint.by} >= {"order_date", "region"}
    assert GroupKey(column="order_date", bucket="month") in hint.by
    assert Measure(column="revenue", agg="sum") in hint.measures
    assert Measure(column="units", agg="sum") in hint.measures
    assert Measure(column="unit_price", agg="mean") in hint.measures
    assert Measure(column="discount", agg="mean") in hint.measures
    assert all(m.column not in {"order_id", "customer_id"} for m in hint.measures)


def test_no_suggestion_for_unrelated(customers, experiment):
    s, hint = suggest(customers, experiment)
    assert all(x.score < 0.3 for x in s)


def test_name_variants_match(customers):
    right = customers.rename(columns={"customer_id": "CustomerID"})
    s, _ = suggest(customers, right)
    assert (s[0].left, s[0].right) == ("customer_id", "CustomerID")


@pytest.mark.parametrize("fmt,bucket", [("%Y-%m", "month"), ("%Y", "year")])
def test_other_grains(fmt, bucket):
    dates = pd.date_range("2024-01-01", periods=400, freq="D")
    left = pd.DataFrame({"d": dates, "v": range(400)})
    right = pd.DataFrame(
        {
            "period": sorted(set(dates.strftime(fmt))),
        }
    )
    s, _ = suggest(left, right)
    assert (s[0].left, s[0].right, s[0].left_bucket) == ("d", "period", bucket)


def test_quarter_and_week_grains():
    dates = pd.date_range("2024-01-01", periods=400, freq="D")
    left = pd.DataFrame({"d": dates})
    q = pd.DataFrame({"q": [f"{p.year}-Q{p.quarter}" for p in sorted(set(dates.to_period("Q")))]})
    assert suggest(left, q)[0][0].left_bucket == "quarter"
    iso = dates.isocalendar()
    w = pd.DataFrame(
        {"w": sorted({f"{y}-W{wk:02d}" for y, wk in zip(iso["year"], iso["week"], strict=True)})}
    )
    assert suggest(left, w)[0][0].left_bucket == "week"


def test_no_hint_when_one_row_per_key(customers):
    right = customers[["customer_id", "plan"]].rename(columns={"plan": "plan2"})
    _, hint = suggest(customers, right)
    assert hint is None


def test_hint_on_right_side(customers, orders):
    s, hint = suggest(customers, orders)
    assert (s[0].left, s[0].right) == ("customer_id", "customer_id")
    assert hint and hint.side == "right" and [g.column for g in hint.by] == ["customer_id"]


def test_lookup_join_is_not_nudged_to_summarize(orders, customers):
    """Orders enriched by a unique-on-id customers table: summarizing orders would collapse them."""
    s, hint = suggest(orders, customers)
    assert (s[0].left, s[0].right) == ("customer_id", "customer_id")
    assert hint is None


def test_text_grain_on_left_pairs_with_date_on_right(orders, targets):
    s, _ = suggest(targets, orders)
    top = [x for x in s[:2] if x.left == "month"]
    assert (
        top and top[0].right == "order_date" and top[0].right_bucket == "month" and top[0].left_bucket is None
    )
    _, hint = suggest(targets, orders)
    assert hint and hint.side == "right" and GroupKey(column="order_date", bucket="month") in hint.by


def test_integer_year_column_aligns_with_dates(orders):
    years = pd.DataFrame({"year": [2023, 2024, 2025], "target": [1.5, 2.5, 3.5]})
    s, _ = suggest(orders, years)
    assert (s[0].left, s[0].right, s[0].left_bucket, s[0].right_bucket) == (
        "order_date",
        "year",
        "year",
        None,
    )
    s, _ = suggest(years, orders)
    assert (s[0].left, s[0].right, s[0].left_bucket, s[0].right_bucket) == (
        "year",
        "order_date",
        None,
        "year",
    )


def test_empty_and_degenerate_inputs():
    assert suggest(pd.DataFrame(), pd.DataFrame({"a": [1]})) == ([], None)
    s, hint = suggest(pd.DataFrame({"a": [None, None]}), pd.DataFrame({"a": [None]}))
    assert s == [] and hint is None


def test_models_are_typed(orders, targets):
    s, hint = suggest(orders, targets)
    assert isinstance(s[0], Suggestion) and isinstance(hint, SummarizeHint) and s[0].reason


def test_suggestions_type_columns_the_way_the_catalog_does():
    """The sheet validates against the catalog's types, so a suggestion must use them too, or accepting it is refused."""
    left = pd.DataFrame({"order_date": ["2025-01-05", "2025-01-20", "2025-02-07", "2025-02-11"] * 3,
                         "zip": [10115, 10117, 10119, 10178] * 3, "units": [1, 2, 3, 4] * 3})
    right = pd.DataFrame({"month": ["2025-01", "2025-02"], "target": [10, 20]})
    ltypes = {"order_date": "date", "zip": "text", "units": "number"}  # a TEXT date column; a VARCHAR zip read as ints
    rtypes = {"month": "text", "target": "number"}
    s, hint = suggest(left, right, ltypes, rtypes)
    assert (s[0].left, s[0].right, s[0].left_bucket) == ("order_date", "month", "month")
    assert hint is not None and {m.column for m in hint.measures} == {"units"}  # never sums the text zip
    _, untyped = suggest(left.assign(order_date=pd.to_datetime(left.order_date)), right)
    assert "zip" in {m.column for m in untyped.measures}  # what the sample alone would have proposed

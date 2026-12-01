from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from pydantic import ValidationError

from adsci.combine.recipe import (
    Condition,
    DatasetRef,
    GroupKey,
    Input,
    KeyPair,
    Measure,
    Recipe,
    Summarize,
    TableRef,
    dataset_slug,
    recipe_type,
    validate_recipe,
)

SAMPLES = Path(__file__).resolve().parents[3] / "sample_data" / "out"


class FakeCatalog:
    def __init__(self, tables: dict, datasets: dict | None = None):
        self.tables = tables
        self.datasets = datasets or {}

    def columns(self, ref):
        if isinstance(ref, DatasetRef):
            return self.datasets.get(ref.dataset, (None, []))[0]
        return self.tables.get((ref.source, ref.table))

    def dataset_inputs(self, dataset_id):
        return self.datasets.get(dataset_id, (None, []))[1]


def _types(df: pd.DataFrame) -> dict[str, str]:
    return {c: recipe_type(df[c]) for c in df.columns}


@pytest.fixture
def catalog():
    orders = pd.read_csv(SAMPLES / "orders.csv")
    orders["order_date"] = pd.to_datetime(orders["order_date"])  # DuckDB loads this column as DATE
    targets = pd.read_excel(SAMPLES / "retail_workbook.xlsx", sheet_name="Targets")
    tables = {("files", "orders"): _types(orders), ("files", "targets"): _types(targets)}
    return FakeCatalog(tables, {"D2": (_types(targets), [TableRef(source="files", table="targets")])})


def T(name):
    return TableRef(source="files", table=name)


def join(left, right, keys, **kw):
    ref = lambda n: T(n.split(".")[1])  # noqa: E731
    return Recipe(name="r", kind="join", inputs=[Input(ref=ref(left)), Input(ref=ref(right))],
                  keys=[KeyPair(left=a, right=b) for a, b in keys], **kw)


def with_filter(cond):
    return Recipe(name="r", kind="stack", inputs=[Input(ref=T("orders"), filter=[cond]), Input(ref=T("orders"))])


def cond(column, op, value=None):
    return Condition(column=column, op=op, value=value)


def test_catalog_types_from_real_columns(catalog):
    cols = catalog.columns(T("orders"))
    assert cols["order_date"] == "date" and cols["revenue"] == "number" and cols["region"] == "text"
    assert cols["promo"] == "bool" and cols["customer_id"] == "number"
    assert catalog.columns(T("targets")) == {"month": "text", "region": "text", "revenue_target": "number"}


def test_join_needs_two_inputs_and_a_key():
    one = [Input(ref=T("orders"))]
    two = [Input(ref=T("orders")), Input(ref=T("targets"))]
    three = two + [Input(ref=T("orders"))]
    with pytest.raises(ValidationError, match="exactly two inputs"):
        Recipe(name="r", kind="join", inputs=three, keys=[KeyPair(left="a", right="a")])
    with pytest.raises(ValidationError):
        Recipe(name="r", kind="join", inputs=one, keys=[KeyPair(left="a", right="a")])
    with pytest.raises(ValidationError, match="at least one key"):
        Recipe(name="r", kind="join", inputs=two)
    with pytest.raises(ValidationError, match="Stack"):
        Recipe(name="r", kind="stack", inputs=two, keys=[KeyPair(left="a", right="a")])
    with pytest.raises(ValidationError):
        Recipe(name="r", kind="stack", inputs=[Input(ref=T("orders"))] * 9)
    with pytest.raises(ValidationError):
        Recipe(name="", kind="stack", inputs=two)
    with pytest.raises(ValidationError):
        Recipe(name="x" * 81, kind="stack", inputs=two)
    assert Recipe(name="ok", kind="stack", inputs=three).keep == "left"


def test_ref_union_round_trips():
    r = Recipe.model_validate({"name": "r", "kind": "stack",
                               "inputs": [{"ref": {"source": "files", "table": "a"}}, {"ref": {"dataset": "D1"}}]})
    assert isinstance(r.inputs[0].ref, TableRef) and isinstance(r.inputs[1].ref, DatasetRef)
    assert Recipe.model_validate_json(r.model_dump_json()) == r


def test_missing_input_and_cycle(catalog):
    assert "Missing input: nope" in validate_recipe(join("files.nope", "files.targets", [("a", "a")]), catalog)
    r = Recipe(name="r", kind="join", inputs=[Input(ref=DatasetRef(dataset="D1")), Input(ref=T("targets"))],
               keys=[KeyPair(left="a", right="a")])
    assert any("can't include itself" in m for m in validate_recipe(r, catalog, self_id="D1"))
    catalog.datasets["D1"] = (catalog.columns(T("targets")), [DatasetRef(dataset="D3")])
    catalog.datasets["D3"] = (catalog.columns(T("targets")), [DatasetRef(dataset="D4")])
    catalog.datasets["D4"] = (catalog.columns(T("targets")), [DatasetRef(dataset="D1")])
    assert any("can't include itself" in m for m in validate_recipe(r, catalog, self_id="D4"))
    ok = Recipe(name="r", kind="join", inputs=[Input(ref=DatasetRef(dataset="D2")), Input(ref=T("orders"))],
                keys=[KeyPair(left="region", right="region")])
    assert validate_recipe(ok, catalog, self_id="D9") == []


def test_filter_validation(catalog):
    msgs = validate_recipe(with_filter(cond("order_date", "between", ["2024-01-01"])), catalog)
    assert any("between needs two values" in m for m in msgs)
    assert validate_recipe(with_filter(cond("region", "in", ["West"] * 201)), catalog)  # over 200
    assert validate_recipe(with_filter(cond("region", "in", ["West"] * 200)), catalog) == []
    assert validate_recipe(with_filter(cond("region", "in", [])), catalog)
    assert validate_recipe(with_filter(cond("order_date", "between", ["2024-01-01", "2024-06-30"])), catalog) == []
    assert any("not found" in m for m in validate_recipe(with_filter(cond("nope", "=", 1)), catalog))
    assert validate_recipe(with_filter(cond("revenue", ">", "abc")), catalog)  # not a number
    assert validate_recipe(with_filter(cond("revenue", ">", "12.5")), catalog) == []
    assert validate_recipe(with_filter(cond("order_date", ">=", "01/02/2024")), catalog)  # not ISO
    assert validate_recipe(with_filter(cond("region", ">", "A")), catalog)  # text can't compare
    assert validate_recipe(with_filter(cond("revenue", "contains", "1")), catalog)  # number can't contain
    assert validate_recipe(with_filter(cond("region", "contains", "We")), catalog) == []
    assert validate_recipe(with_filter(cond("region", "is_empty")), catalog) == []
    assert validate_recipe(with_filter(cond("region", "is_empty", "x")), catalog)  # takes no value
    assert validate_recipe(with_filter(cond("region", "=")), catalog)  # needs a value
    assert validate_recipe(with_filter(cond("promo", "=", True)), catalog) == []


def test_summarize_validation(catalog):
    def summ(by, measures):
        s = Summarize(by=[GroupKey(column=c, bucket=b) for c, b in by], measures=[Measure(column=c, agg=a) for c, a in measures])
        return Recipe(name="r", kind="stack", inputs=[Input(ref=T("orders"), summarize=s), Input(ref=T("orders"))])

    assert validate_recipe(summ([("order_date", "month"), ("region", None)], [("revenue", "sum"), ("order_id", "count")]), catalog) == []
    assert any("not found" in m for m in validate_recipe(summ([("zip", None)], [("revenue", "sum")]), catalog))
    assert validate_recipe(summ([("region", "month")], [("revenue", "sum")]), catalog)  # bucket needs a date
    assert validate_recipe(summ([("region", None)], [("region", "sum")]), catalog)  # sum of text
    assert validate_recipe(summ([("region", None)], [("order_date", "mean")]), catalog)
    assert validate_recipe(summ([("region", None)], [("order_date", "max")]), catalog) == []
    assert validate_recipe(summ([("region", None)], [("region", "min")]), catalog)  # min of text
    assert validate_recipe(summ([("region", None)], [("region", "count")]), catalog) == []
    assert validate_recipe(summ([], []), catalog)  # nothing to summarize
    assert validate_recipe(summ([("region", None)], [("revenue", "sum"), ("revenue", "sum")]), catalog)  # clash


def join_summarized(left, by, measures, right, keys):
    s = Summarize(by=[GroupKey(column=c, bucket=b) for c, b in by], measures=[Measure(column=c, agg=a) for c, a in measures])
    return Recipe(name="r", kind="join", inputs=[Input(ref=T(left), summarize=s), Input(ref=T(right))],
                  keys=[KeyPair(left=a, right=b) for a, b in keys])


def test_keys_checked_after_summarize(catalog):
    r = join_summarized("orders", by=[("order_date", "month"), ("region", None)], measures=[("revenue", "sum")],
                        right="targets", keys=[("order_date_month", "month"), ("region", "region")])
    assert validate_recipe(r, catalog) == []
    # the raw column no longer exists after summarizing
    r = join_summarized("orders", by=[("order_date", "month")], measures=[("revenue", "sum")],
                        right="targets", keys=[("order_date", "month")])
    assert any("order_date" in m and "orders" in m for m in validate_recipe(r, catalog))
    # aggregate output names
    r = join_summarized("orders", by=[("region", None)], measures=[("revenue", "mean"), ("units", "count")],
                        right="targets", keys=[("region", "region")])
    assert validate_recipe(r, catalog) == []
    r = join_summarized("orders", by=[("region", None)], measures=[("revenue", "mean"), ("units", "count")],
                        right="targets", keys=[("revenue_mean", "revenue_target"), ("row_count", "revenue_target")])
    assert validate_recipe(r, catalog) == []
    r = join_summarized("orders", by=[("region", None)], measures=[("revenue", "sum")],
                        right="targets", keys=[("region", "nope")])
    assert any("nope" in m for m in validate_recipe(r, catalog))


def test_key_type_mismatch_message(catalog):
    msgs = validate_recipe(join("files.orders", "files.targets", [("order_date", "month")]), catalog)
    assert msgs == ['orders.order_date is a date and targets.month is text. '
                    'Turn on "Ignore case and spaces" or group orders by month.']
    assert validate_recipe(join("files.orders", "files.targets", [("order_date", "month")], normalize=True), catalog) == []
    assert any("is a number and" in m for m in validate_recipe(join("files.orders", "files.targets", [("units", "region")]), catalog))
    assert validate_recipe(join("files.orders", "files.targets", [("region", "region")]), catalog) == []


def test_dataset_slug():
    assert dataset_slug("Orders vs Targets 2025!") == "orders_vs_targets_2025"
    assert dataset_slug("Select") == "select_"

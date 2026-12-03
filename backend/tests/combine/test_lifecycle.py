"""What happens around a saved dataset: the column types the UI is offered, edits that drop columns other datasets
read, sources coming back, chained snapshots, re-uploaded files."""

from __future__ import annotations

import pandas as pd
import pytest

from adsci.combine.recipe import Recipe, TableRef, dataset_slug
from adsci.combine.service import BreakingEdit, RecipeError
from tests.combine.conftest import DB, ORDERS, RECIPE_ORDERS_SUMMED_JOIN_TARGETS, TARGETS, SampleDb


def R(d: dict, **changes) -> Recipe:  # noqa: N802 - reads like a constructor
    return Recipe.model_validate({**d, **changes})


def statuses(svc) -> dict[str, tuple[str, str | None]]:
    return {d.name: (d.status, d.problem) for d in svc.list()}


def views(svc) -> set[str]:
    return {r[0] for r in svc.session.files.execute("SELECT view_name FROM duckdb_views() WHERE schema_name = 'combined'")}


# --- I1: one source of column types -----------------------------------------------------------------------


def test_column_types_come_from_the_recipe_catalog(svc, session):
    declared = {c.name: c.dtype for t in session.sources[DB].schema() if t.name == "orders" for c in t.columns}
    assert declared["order_date"].upper() == "TEXT"  # SQLite keeps dates as text
    types = svc.column_types(TableRef(**ORDERS))
    assert types["order_date"] == "date" and types["region"] == "text" and types["revenue"] == "number"
    assert list(types) == list(declared)  # every column, in table order
    assert svc.column_types(TableRef(**TARGETS))["month"] == "text"
    d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    from adsci.combine.recipe import DatasetRef

    assert svc.column_types(DatasetRef(dataset=d.id))["revenue"] == "number"
    with pytest.raises(RecipeError, match="Missing input: ghost"):
        svc.column_types(TableRef(source=DB, table="ghost"))


# --- I2: edits that drop columns other datasets read --------------------------------------------------------


MEAN = {**RECIPE_ORDERS_SUMMED_JOIN_TARGETS, "inputs": [
    {**RECIPE_ORDERS_SUMMED_JOIN_TARGETS["inputs"][0], "summarize": {
        "by": [{"column": "order_date", "bucket": "month"}, {"column": "region"}],
        "measures": [{"column": "revenue", "agg": "mean"}]}},
    RECIPE_ORDERS_SUMMED_JOIN_TARGETS["inputs"][1]]}


def _readers(svc, base_id: str):
    west = svc.create(R({"name": "big months", "kind": "stack", "inputs": [
        {"ref": {"dataset": base_id}, "filter": [{"column": "revenue", "op": ">", "value": 0}]}, {"ref": TARGETS}]}))
    again = svc.create(R({"name": "big months again", "kind": "stack",
                          "inputs": [{"ref": {"dataset": west.id}}, {"ref": TARGETS}]}))
    plain = svc.create(R({"name": "everything", "kind": "stack", "inputs": [{"ref": {"dataset": base_id}}, {"ref": TARGETS}]}))
    return west, again, plain


def test_preview_of_an_edit_lists_changed_columns_and_the_datasets_it_breaks(svc):
    base = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    _readers(svc, base.id)
    p = svc.preview(R(MEAN), base.id)
    assert p.removed_columns == ["revenue"] and p.added_columns == ["revenue_mean"]
    assert p.breaks == ["big months", "big months again"]  # "everything" reads no column by name: it adapts
    assert svc.preview(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS, name="renamed"), base.id).breaks == []
    fresh = svc.preview(R(MEAN, name="new one"))
    assert (fresh.removed_columns, fresh.added_columns, fresh.breaks) == ([], [], [])


def test_saving_an_edit_that_breaks_others_needs_a_confirm(svc):
    base = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    _readers(svc, base.id)
    with pytest.raises(BreakingEdit) as e:
        svc.update(base.id, R(MEAN))
    assert e.value.names == ["big months", "big months again"] and e.value.columns == ["revenue"]
    assert {s for s, _ in statuses(svc).values()} == {"ok"}  # nothing was saved
    assert svc.list()[0].recipe.inputs[0].summarize.measures[0].agg == "sum"

    svc.update(base.id, R(MEAN), confirm_breaking=True)
    out = statuses(svc)
    assert out["orders + targets"] == ("ok", None) and out["everything"] == ("ok", None)
    assert out["big months"] == ("broken", "Missing column revenue from orders + targets.")
    assert out["big months again"] == ("broken", "Reads big months, which is broken.")
    assert dataset_slug("big months") not in views(svc)


# --- M1: a source that comes back rebuilds the datasets that read it ----------------------------------------


def test_a_source_added_again_rebuilds_its_datasets(svc, session, settings):
    d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    path = session.sources[DB].cfg.database
    session.sources.pop(DB).close()
    svc.mark_broken_for(DB)
    assert statuses(svc)["orders + targets"] == ("broken", "Missing input: orders")
    session.sources[DB] = SampleDb(path, settings)
    calls = session.sources[DB].calls
    svc.source_changed(DB)
    [out] = svc.list()
    assert (out.status, out.rows, out.problem) == ("ok", 48, None) and dataset_slug(d.name) in views(svc)
    assert session.sources[DB].calls == calls  # rebuilt from the kept snapshot, nothing pulled


def test_a_broken_dataset_never_suggests_refresh(svc, session):
    d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    session.files.execute(f'DROP VIEW combined."{dataset_slug(d.name)}"')
    [out] = svc.list()
    assert out.status == "broken" and "Refresh" not in out.problem


# --- M3: chained datasets see their upstream snapshots -----------------------------------------------------


def test_chained_dataset_shows_and_refreshes_upstream_snapshots(svc, session):
    import sqlite3

    base = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    chained = svc.create(R({"name": "stacked", "kind": "stack", "inputs": [{"ref": {"dataset": base.id}}, {"ref": TARGETS}]}))
    assert [s.table for s in chained.snapshots] == ["orders"] and chained.rows == 96
    assert "; snapshot " in svc.describe()[dataset_slug("stacked")]
    with sqlite3.connect(session.sources[DB].cfg.database) as con:
        con.execute("DELETE FROM orders WHERE region = 'West'")
    [after] = svc.refresh(chained.id)
    assert after.snapshots[0].taken_at > chained.snapshots[0].taken_at and after.rows == 84  # 36 + 48
    assert {d.name: d.rows for d in svc.list()} == {"orders + targets": 36, "stacked": 84}


# --- M8: re-uploading a file recounts the datasets that read it --------------------------------------------


def test_reuploaded_file_recounts_its_datasets(svc, session, tmp_path):
    csv = tmp_path / "sales.csv"
    pd.DataFrame({"region": ["West", "East", "North"], "units": [1, 2, 3]}).to_csv(csv, index=False)
    session.files.add_file(csv)
    sales = {"source": "files", "table": "sales"}
    d = svc.create(R({"name": "sales twice", "kind": "stack", "inputs": [{"ref": sales}, {"ref": sales}]}))
    assert d.rows == 6
    pd.DataFrame({"region": ["West"] * 5, "units": range(5)}).to_csv(csv, index=False)
    session.files.add_file(csv)
    svc.source_changed("files")
    assert [x.rows for x in svc.list()] == [10]
    svc._register_source()
    assert {t.name: t.row_count for t in session.sources["combined"].schema()} == {"sales_twice": 10}

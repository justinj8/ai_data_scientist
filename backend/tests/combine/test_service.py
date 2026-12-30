from __future__ import annotations

import shutil
import threading

import pytest

from adsci.app.sessions import SessionManager
from adsci.combine.recipe import Recipe
from adsci.combine.service import EXPLOSION_LIMIT, PREVIEW_ROWS, CombineService
from adsci.combine.snapshots import snapshot_key
from adsci.combine.source import CombinedDataSource
from adsci.data.databases import ConnectionConfig
from tests.combine.conftest import (
    CUSTOMERS,
    DB,
    ORDERS,
    RECIPE_MANY_TO_MANY_ON_REGION,
    RECIPE_ORDERS_JOIN_CUSTOMERS,
    RECIPE_ORDERS_SUMMED_JOIN_TARGETS,
    RECIPE_STACK_2025_SHEET_AND_2024_DB,
    RECIPE_TARGETS_WEST_JOIN,
    SAMPLE_OUT,
    TARGETS,
    SampleDb,
)


def R(d: dict, **changes) -> Recipe:  # noqa: N802 - reads like a constructor
    return Recipe.model_validate({**d, **changes})


def d_slug(d) -> str:
    from adsci.combine.recipe import dataset_slug

    return dataset_slug(d.name)


def combined(svc):
    return svc.session.get_source("combined")


def snap_tables(svc) -> set[str]:
    return {r[0] for r in svc.session.files.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_catalog = current_database() "
        "AND table_schema = 'snap'")}


def views(svc) -> dict[str, str]:
    return dict(svc.session.files.execute("SELECT view_name, sql FROM duckdb_views() WHERE schema_name = 'combined'"))


# --- planted truth on the sample ----------------------------------------------------------------------------


def test_orders_by_month_region_join_targets(svc):
    d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))  # filter 2025, sum revenue by month & region, keep left
    assert d.status == "ok" and d.rows == 48 and d.problem is None
    p = svc.preview(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    assert p.match.right_matched >= 46 and p.match.right_total == 48
    assert p.match.left_total == 48 and p.match.max_fanout == 1 and p.row_count == p.estimated_rows == 48
    assert p.columns == ["order_date_month", "region", "revenue", "revenue_target"] and len(p.rows) == 48
    assert [s.table for s in d.snapshots] == ["orders"] and d.snapshots[0].rows == 48
    df = combined(svc).query(f'SELECT * FROM "{d_slug(d)}"')
    assert len(df) == 48 and df["revenue_target"].notna().sum() >= 46


def test_orders_join_customers_all_matched(svc):
    p = svc.preview(R(RECIPE_ORDERS_JOIN_CUSTOMERS))
    assert p.row_count == 71_630 and p.match.left_matched == 71_630
    assert p.match.left_total == 71_630 and p.match.right_total == 5_000 and p.match.max_fanout == 1
    assert len(p.rows) == PREVIEW_ROWS and "customers_region" in p.columns
    # a many-to-one lookup on the customer id: customers' columns are attributes, so nothing is repeated wrongly
    assert p.warnings == []


def test_stack_2025_sheet_with_2024_orders(svc, truth):
    d = svc.create(R(RECIPE_STACK_2025_SHEET_AND_2024_DB))
    assert d.rows == truth["orders_2024_count"] + truth["orders_2025_count"]
    assert "source_table" in svc.session.get_source("combined").query(f'SELECT * FROM "{d_slug(d)}" LIMIT 1').columns
    by_origin = combined(svc).query(
        f'SELECT source_table, count(*) AS n, min(order_date) AS lo FROM "{d_slug(d)}" GROUP BY 1 ORDER BY 1')
    assert dict(zip(by_origin.source_table, by_origin.n, strict=True)) == {
        "orders": truth["orders_2024_count"], "retail_workbook__orders_2025": truth["orders_2025_count"]}
    # order_date is a real date on both sides (the database's ISO text is read as a date), so it isn't cast to text
    types = dict(svc.session.files.execute(
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'combined' "
        "AND table_name = ?", [d_slug(d)]))
    assert types["order_date"].startswith("TIMESTAMP") and types["promo"] == "VARCHAR"  # bool vs 0/1 -> text
    p = svc.preview(R(RECIPE_STACK_2025_SHEET_AND_2024_DB))
    assert p.match.left_total == 0 and p.match.max_fanout == 0 and p.row_count == d.rows
    assert any("promo" in w and "text" in w for w in p.warnings)
    assert not any("order_date" in w for w in p.warnings)


def test_filter_targets_west(svc):
    p = svc.preview(R(RECIPE_TARGETS_WEST_JOIN))
    assert p.row_count == 12 and p.match.left_total == 12 and p.match.left_matched == 12


def test_explosion_guard_rejects_save(svc):
    with pytest.raises(ValueError, match="Summarize one side first"):
        svc.create(R(RECIPE_MANY_TO_MANY_ON_REGION))  # orders x customers on region
    assert svc.list() == [] and views(svc) == {} and snap_tables(svc) == set()
    p = svc.preview(R(RECIPE_MANY_TO_MANY_ON_REGION))
    assert p.estimated_rows > EXPLOSION_LIMIT and len(p.rows) == PREVIEW_ROWS
    [guard] = [w for w in p.warnings if w.startswith("This would create about")]
    assert guard == (f"This would create about {p.estimated_rows:,} rows because keys repeat on both sides. "
                     "Summarize one side first.")
    d = svc.create(R(RECIPE_ORDERS_JOIN_CUSTOMERS))
    with pytest.raises(ValueError, match="Summarize one side first"):  # update is guarded too
        svc.update(d.id, R(RECIPE_MANY_TO_MANY_ON_REGION, name=d.name))
    assert svc.list()[0].recipe == R(RECIPE_ORDERS_JOIN_CUSTOMERS)


def test_preview_counts_match_the_saved_view(svc):
    for recipe in (RECIPE_ORDERS_JOIN_CUSTOMERS, {**RECIPE_ORDERS_JOIN_CUSTOMERS, "keep": "all"},
                   {**RECIPE_TARGETS_WEST_JOIN, "keep": "matches"}, {**RECIPE_TARGETS_WEST_JOIN, "keep": "all"}):
        r = R(recipe, name=f"check {recipe['keep']} {recipe['name']}")
        p = svc.preview(r)
        d = svc.create(r)
        assert p.row_count == d.rows == combined(svc).query(f'SELECT count(*) AS n FROM "{d_slug(d)}"').n[0]


# --- binding carries from the Task 3 review ----------------------------------------------------------------


def test_preview_uses_temp_tables_and_save_promotes_before_the_view(svc):  # carry (a)
    db = svc.session.sources[DB]
    svc.preview(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    assert views(svc) == {} and snap_tables(svc) == set() and svc.store.snapshots("W") == {}
    calls = db.calls
    d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    assert db.calls == calls  # the preview's copy is promoted, not pulled again
    sql = views(svc)[d_slug(d)]
    assert "snap." in sql and "temp." not in sql
    assert snap_tables(svc) == set(svc.store.snapshots("W")) == {d.snapshots[0].key}


def test_gc_runs_inside_the_workspace_lock(svc, monkeypatch):  # carry (b)
    seen: list[tuple[bool, set[str], set[str]]] = []
    mgr = svc.snapshots
    real_gc = mgr.gc

    def spy(referenced: set[str]) -> None:
        stored = {snapshot_key(i.ref.source, i) for d in svc.list() for i in d.recipe.inputs
                  if getattr(i.ref, "source", None) == DB}
        seen.append((svc._lock._is_owned(), set(referenced), stored))
        real_gc(referenced)

    monkeypatch.setattr(mgr, "gc", spy)
    a = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    b = svc.create(R(RECIPE_ORDERS_JOIN_CUSTOMERS))
    svc.delete(a.id)
    assert seen and all(owned and referenced == stored for owned, referenced, stored in seen)
    assert snap_tables(svc) == {s.key for s in b.snapshots}

    # saves and deletes from several threads never drop a snapshot a saved dataset still reads
    errors: list[BaseException] = []

    def churn(i: int) -> None:
        try:
            d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS, name=f"churn {i}"))
            svc.delete(d.id)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=churn, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    [left] = svc.list()
    assert left.status == "ok" and snap_tables(svc) == {s.key for s in left.snapshots}
    assert combined(svc).query(f'SELECT count(*) AS n FROM "{d_slug(left)}"').n[0] == 71_630


def test_integral_float_keys_match_integer_text_when_normalized(svc, tmp_path, settings):  # carry (c)
    import sqlite3

    path = tmp_path / "accounts.db"
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE accounts (customer_id INTEGER, label TEXT)")
        con.executemany("INSERT INTO accounts VALUES (?, ?)", [(1, "a"), (2, "b"), (None, "c")])
    svc.session.sources["acct"] = SampleDb(path, settings, name="acct")
    csv = tmp_path / "people.csv"
    csv.write_text("customer_id,name\n1,Ann\n2,Bo\nx9,Cy\n")
    svc.session.files.add_file(csv)
    recipe = {"name": "people + accounts", "kind": "join",
              "inputs": [{"ref": {"source": "files", "table": "people"}}, {"ref": {"source": "acct", "table": "accounts"}}],
              "keys": [{"left": "customer_id", "right": "customer_id"}], "keep": "left", "normalize": True}
    # the NULL makes pandas read the integer column as float (1.0, 2.0); as text that must still be "1", "2"
    p = svc.preview(R(recipe))
    assert p.match.left_matched == 2 and p.match.right_matched == 2 and p.match.right_total == 3
    assert "1 row has an empty key and won't match." in p.warnings
    d = svc.create(R(recipe))
    df = combined(svc).query(f'SELECT * FROM "{d_slug(d)}" ORDER BY name')
    assert list(df["label"].fillna("-")) == ["a", "b", "-"]


def test_col_types_come_from_one_catalog(svc, monkeypatch):  # carry (d)
    mgr = svc.snapshots
    seen: list[tuple[str, dict | None]] = []
    real_ensure, real_refresh, real_pull = mgr.ensure, mgr.refresh, mgr.pull

    def ensure(source_name, src, inp, *, preview, col_types=None):
        seen.append(("ensure", col_types))
        return real_ensure(source_name, src, inp, preview=preview, col_types=col_types)

    def refresh(key, src, inp, *, col_types=None, pulled=None):
        seen.append(("refresh", col_types))
        return real_refresh(key, src, inp, col_types=col_types, pulled=pulled)

    def pull(src, inp, col_types=None):
        seen.append(("pull", col_types))
        return real_pull(src, inp, col_types)

    monkeypatch.setattr(mgr, "ensure", ensure)
    monkeypatch.setattr(mgr, "refresh", refresh)
    monkeypatch.setattr(mgr, "pull", pull)
    d = svc.create(R(RECIPE_STACK_2025_SHEET_AND_2024_DB))
    svc.refresh(d.id)
    expected = svc.catalog().columns(R(RECIPE_STACK_2025_SHEET_AND_2024_DB).inputs[1].ref)
    assert expected["order_date"] == "date"  # SQLite declares TEXT; the catalog reads the ISO values as dates
    assert seen and all(types == expected for _, types in seen)
    assert {kind for kind, _ in seen} == {"ensure", "pull", "refresh"}


def test_snapshot_manager_lives_with_the_files_source(svc, session):  # carry (e)
    assert svc.snapshots is svc.snapshots and svc.snapshots.files is session.files
    old = svc.snapshots
    session.sources.pop("files").close()  # the files source is replaced (reopened from the same file)
    assert svc.snapshots is not old and svc.snapshots.files is session.files


def test_combined_schema_uses_cached_counts(svc, monkeypatch):  # carry (g)
    d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    src = combined(svc)
    [t] = src.schema()
    assert t.name == d_slug(d) and t.row_count == 48
    monkeypatch.setitem(svc._row_counts, d_slug(d), 7)  # the schema reads the cached count, never count(*)
    assert src.schema()[0].row_count == 7


def test_combined_source_without_counts_still_counts(tmp_path):
    from adsci.data.files import FileDataSource

    files = FileDataSource("files", tmp_path / "c.duckdb")
    files.execute('CREATE VIEW combined."x" AS SELECT 1 AS a')
    assert CombinedDataSource(files).schema()[0].row_count == 1
    assert CombinedDataSource(files, row_counts=dict).schema()[0].row_count is None
    files.close()


# --- chaining, refresh, restore, status ---------------------------------------------------------------------


def test_chaining_and_cycle(svc):
    base = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    chained = {
        "name": "regions vs customers", "kind": "join",
        "inputs": [
            {"ref": {"dataset": base.id}, "summarize": {"by": [{"column": "region"}], "measures": [
                {"column": "revenue", "agg": "sum"}, {"column": "revenue_target", "agg": "sum"}]}},
            {"ref": CUSTOMERS, "summarize": {"by": [{"column": "region"}], "measures": [
                {"column": "customer_id", "agg": "count"}]}},
        ],
        "keys": [{"left": "region", "right": "region"}], "keep": "left",
    }
    d2 = svc.create(R(chained))
    assert d2.status == "ok" and d2.rows == 4
    df = combined(svc).query(f'SELECT * FROM "{d_slug(d2)}" ORDER BY region')
    assert list(df.columns) == ["region", "revenue", "revenue_target", "row_count"] and df["row_count"].sum() == 5_000

    # a dataset can't include itself, directly or through another dataset
    with pytest.raises(ValueError, match="can't include itself"):
        svc.update(base.id, R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS, inputs=[{"ref": {"dataset": base.id}}, {"ref": TARGETS}]))
    with pytest.raises(ValueError, match="can't include itself"):
        svc.update(base.id, R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS,
                              inputs=[{"ref": {"dataset": d2.id}}, {"ref": TARGETS}]))

    # messages and the stack's source_table name datasets by name, never by id
    bad = R(chained, name="bad", inputs=[{"ref": {"dataset": base.id}, "filter": [
        {"column": "nope", "op": "=", "value": "x"}]}, chained["inputs"][1]])
    with pytest.raises(ValueError) as e:
        svc.create(bad)
    assert "Column nope not found in orders + targets." in e.value.messages and base.id not in str(e.value)
    stack = svc.create(R({"name": "stacked", "kind": "stack", "inputs": [{"ref": {"dataset": base.id}}, {"ref": TARGETS}]}))
    origins = set(combined(svc).query(f'SELECT DISTINCT source_table FROM "{d_slug(stack)}"').source_table)
    assert origins == {"orders + targets", "retail_workbook__targets"}

    # editing the base keeps its id, renames its view and rebuilds the datasets that read it
    renamed = svc.update(base.id, R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS, name="orders vs targets"))
    assert renamed.id == base.id and d_slug(base) not in views(svc) and "orders_vs_targets" in views(svc)
    assert {d.name: d.status for d in svc.list()} == {
        "orders vs targets": "ok", "regions vs customers": "ok", "stacked": "ok"}
    assert len(combined(svc).query(f'SELECT * FROM "{d_slug(d2)}"')) == 4

    # names stay unique per workspace
    with pytest.raises(ValueError, match="already exists"):
        svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS, name="Orders vs Targets"))


def test_refresh_all_and_unavailable_source(svc, session):
    d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    files_only = svc.create(R({"name": "targets twice", "kind": "stack", "inputs": [{"ref": TARGETS}, {"ref": TARGETS}]}))
    first = d.snapshots[0].taken_at
    db = session.sources[DB]
    [again, _] = svc.refresh(None)
    assert again.snapshots[0].taken_at > first and again.snapshots[0].error is None and again.rows == 48

    db.error = "unable to open database file"
    [kept] = svc.refresh(d.id)
    assert kept.status == "ok" and kept.rows == 48
    assert kept.snapshots[0].error == "unable to open database file" and kept.snapshots[0].taken_at == again.snapshots[0].taken_at
    assert len(combined(svc).query(f'SELECT * FROM "{d_slug(d)}"')) == 48  # the view still reads the old snapshot
    assert svc.list()[0].snapshots[0].error == "unable to open database file"  # the error stays with the dataset

    # a source that is saved but unavailable keeps its snapshot too
    session.sources.pop(DB).close()
    session.unavailable[DB] = "Couldn't connect: database is locked"
    outs = {o.name: o for o in svc.refresh(None)}
    assert outs["orders + targets"].status == "ok" and outs[files_only.name].status == "ok"
    assert outs["orders + targets"].snapshots[0].error == "Couldn't connect: database is locked"


def test_refresh_reads_new_rows(svc, session):
    import sqlite3

    d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    with sqlite3.connect(session.sources[DB].cfg.database) as con:
        con.execute("DELETE FROM orders WHERE region = 'West'")
    [after] = svc.refresh(d.id)
    assert after.rows == 36  # 12 months x the 3 regions left
    df = combined(svc).query(f'SELECT * FROM "{d_slug(d)}" WHERE region = \'West\'')
    assert df.empty
    p = svc.preview(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    assert p.match.left_total == 36


def test_restore_recreates_missing_views(svc, session, ws_store):
    d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    d2 = svc.create(R({"name": "stacked", "kind": "stack", "inputs": [{"ref": {"dataset": d.id}}, {"ref": TARGETS}]}))
    session.files.execute(f'DROP VIEW combined."{d_slug(d2)}"')
    session.files.execute(f'DROP VIEW combined."{d_slug(d)}"')
    calls = session.sources[DB].calls
    fresh = CombineService(session, ws_store)  # a rebuilt session gets a new service
    fresh.restore()
    assert session.sources[DB].calls == calls  # the saved snapshot is reused, nothing is pulled
    assert set(views(fresh)) == {d_slug(d), d_slug(d2)}
    assert [(o.status, o.rows) for o in fresh.list()] == [("ok", 48), ("ok", 96)]
    assert len(combined(fresh).query(f'SELECT * FROM "{d_slug(d2)}"')) == 96

    # a lost snapshot is pulled again when its source is available
    session.files.execute(f'DROP VIEW combined."{d_slug(d2)}"')
    session.files.execute(f'DROP VIEW combined."{d_slug(d)}"')
    session.files.execute(f'DROP TABLE snap."{d.snapshots[0].key}"')
    again = CombineService(session, ws_store)
    again.restore()
    assert [o.status for o in again.list()] == ["ok", "ok"] and session.sources[DB].calls == calls + 1


def test_broken_when_input_missing(svc, session):
    d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    svc.create(R({"name": "stacked", "kind": "stack", "inputs": [{"ref": {"dataset": d.id}}, {"ref": TARGETS}]}))
    other = svc.create(R({"name": "targets twice", "kind": "stack", "inputs": [{"ref": TARGETS}, {"ref": TARGETS}]}))
    assert svc.used_by(DB) == ["orders + targets", "stacked"] and svc.used_by("nope") == []

    session.sources.pop(DB).close()  # the source is removed: its rows drop out of the catalog
    svc.mark_broken_for(DB)
    outs = {o.name: o for o in svc.list()}
    assert (outs["orders + targets"].status, outs["orders + targets"].problem) == ("broken", "Missing input: orders")
    assert (outs["stacked"].status, outs["stacked"].problem) == ("broken", "Missing input: orders")  # propagated
    assert outs["orders + targets"].rows is None and outs[other.name].status == "ok"
    assert set(views(svc)) == {d_slug(other)}  # broken datasets aren't offered as tables
    assert [t.name for t in combined(svc).schema()] == [d_slug(other)]
    assert d.snapshots[0].key in snap_tables(svc)  # never deleted silently: the recipe and snapshot stay
    with pytest.raises(ValueError, match="Missing input: orders"):
        svc.preview(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))

    # deleting a dataset another one reads breaks the reader, naming no id
    svc.delete(d.id)
    [st] = [o for o in svc.list() if o.name == "stacked"]
    assert st.status == "broken" and st.problem == "Missing input: a deleted combined dataset"
    assert snap_tables(svc) == set() and svc.store.snapshots("W") == {}  # no dataset reads it any more


def test_partial_when_snapshot_truncated(session, ws_store):
    svc = CombineService(session, ws_store, cap=6_000)  # orders (71,630) is cut; customers (5,000) fits
    p = svc.preview(R(RECIPE_ORDERS_JOIN_CUSTOMERS))
    assert p.match.left_total == 6_000
    assert "orders is a partial snapshot: only the first 6,000 rows were copied." in p.warnings
    d = svc.create(R(RECIPE_ORDERS_JOIN_CUSTOMERS))
    assert d.status == "partial" and d.problem is None and d.rows == 6_000
    assert {s.table: s.truncated for s in d.snapshots} == {"orders": True, "customers": False}
    chained = svc.create(R({"name": "again", "kind": "stack", "inputs": [{"ref": {"dataset": d.id}}, {"ref": {"dataset": d.id}}]}))
    assert chained.status == "partial"


def test_validation_messages_are_collected(svc):
    with pytest.raises(ValueError) as e:
        svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS, keys=[{"left": "nope", "right": "month"}]))
    assert e.value.messages == ["Join key nope not found in orders."]
    with pytest.raises(ValueError, match="Missing input: ghost"):
        svc.preview(R(RECIPE_ORDERS_JOIN_CUSTOMERS, inputs=[{"ref": {"source": DB, "table": "ghost"}}, {"ref": ORDERS}]))
    with pytest.raises(KeyError):
        svc.update("nope", R(RECIPE_ORDERS_JOIN_CUSTOMERS))
    with pytest.raises(KeyError):
        svc.delete("nope")


# --- session integration: restart and duplicate ---------------------------------------------------------------


def test_session_restart_and_duplicate_keep_only_referenced_snapshots(settings):
    mgr = SessionManager(settings)
    s = mgr.create("W")
    s.files.add_file(SAMPLE_OUT / "retail_workbook.xlsx")
    db = s.dir / "retail.db"
    shutil.copy(SAMPLE_OUT / "retail.db", db)
    cfg = ConnectionConfig(engine="sqlite", database=str(db))
    mgr.store.put_source(s.id, DB, cfg)
    s.sources[DB] = mgr._open_source(DB, cfg)
    d = s.combine.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    orphan = s.combine.snapshots.ensure(DB, s.sources[DB], R(RECIPE_ORDERS_JOIN_CUSTOMERS).inputs[1], preview=False)
    assert orphan.key in mgr.store.snapshots(s.id)

    copy = mgr.duplicate(s.id)
    assert set(mgr.store.snapshots(copy.id)) == {d.snapshots[0].key}
    assert {r[0] for r in copy.files.execute("SELECT table_name FROM information_schema.tables "
                                              "WHERE table_schema = 'snap'")} == {d.snapshots[0].key}
    [cd] = copy.combine.list()
    assert (cd.id, cd.status, cd.rows) == (d.id, "ok", 48)
    assert len(copy.get_source("combined").query(f'SELECT * FROM "{d_slug(d)}"')) == 48

    mgr.close_all()
    again = SessionManager(settings, mgr.store).get(s.id)  # a restart: the session is rebuilt from the store
    [rd] = again.combine.list()
    assert (rd.status, rd.rows, rd.snapshots[0].taken_at) == ("ok", 48, d.snapshots[0].taken_at)
    assert again.get_source("combined").schema()[0].row_count == 48
    assert len(again.get_source("combined").query(f'SELECT * FROM "{d_slug(d)}"')) == 48
    again.close()


def test_workspace_without_datasets_gets_no_combined_source(settings):
    mgr = SessionManager(settings)
    s = mgr.create("Empty")
    assert "combined" not in s.sources and not (s.dir / "files.duckdb").exists()
    assert s.combine.list() == []
    mgr.close_all()



# --- review fixes -------------------------------------------------------------------------------------------


def _sqlite(path, ddl: str, rows: list[tuple], table: str) -> None:
    import sqlite3

    with sqlite3.connect(path) as con:
        con.execute(ddl)
        con.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(rows[0]))})", rows)


ORDER_LINES_2025 = {  # one row per order, with its month: still at order level, so targets repeat per order
    "ref": ORDERS, "filter": [{"column": "order_date", "op": "between", "value": ["2025-01-01", "2025-12-31"]}],
    "summarize": {"by": [{"column": "order_id"}, {"column": "order_date", "bucket": "month"}, {"column": "region"}],
                  "measures": [{"column": "revenue", "agg": "sum"}]},
}


def test_fan_out_warnings_follow_which_side_repeats(svc):
    # only the left repeats, and the right has a measure: its totals would be counted many times
    p = svc.preview(R({"name": "lines + targets", "kind": "join", "inputs": [ORDER_LINES_2025, {"ref": TARGETS}],
                       "keys": [{"left": "order_date_month", "right": "month"}, {"left": "region", "right": "region"}]}))
    [w] = p.warnings
    n = round(p.match.left_matched / p.match.right_matched)
    assert w == (f"Each retail_workbook__targets row is repeated for about {n:,} orders rows, so totals of "
                 f"revenue_target will be counted {n:,} times. Summarize orders first?")
    # the right repeats per left key: left rows are duplicated
    p = svc.preview(R(RECIPE_ORDERS_JOIN_CUSTOMERS, inputs=[{"ref": CUSTOMERS}, {"ref": ORDERS}]))
    assert p.warnings == [f"Some customers rows appear up to {p.match.max_fanout:,} times because orders has "
                          "repeated keys."] and p.match.max_fanout > 1
    # both repeat: the strong warning, and the guard text once past the limit
    p = svc.preview(R(RECIPE_MANY_TO_MANY_ON_REGION))
    assert (f"Keys repeat on both sides: about {p.row_count:,} rows instead of {p.match.left_total:,}. "
            "Summarize one side first.") in p.warnings


def test_guard_wording_depends_on_which_sides_repeat():
    from adsci.combine.service import explosion_message

    assert explosion_message(3_000_000, both=True) == (
        "This would create about 3,000,000 rows because keys repeat on both sides. Summarize one side first.")
    assert explosion_message(3_000_000, both=False) == "This would create about 3,000,000 rows. Filter or summarize first."


def test_refresh_recounts_every_dataset_reading_the_snapshot(svc, session):
    import sqlite3

    a = svc.create(R(RECIPE_ORDERS_JOIN_CUSTOMERS))
    b = svc.create(R({"name": "orders and targets", "kind": "stack", "inputs": [{"ref": ORDERS}, {"ref": TARGETS}]}))
    c = svc.create(R({"name": "b again", "kind": "stack", "inputs": [{"ref": {"dataset": b.id}}, {"ref": TARGETS}]}))
    with sqlite3.connect(session.sources[DB].cfg.database) as con:
        con.execute("DELETE FROM orders WHERE region = 'West'")
    svc.refresh(a.id)  # re-pulls orders, which b (and c through b) read too
    src = combined(svc)
    counts = {t.name: t.row_count for t in src.schema()}
    for d in svc.list():
        real = src.query(f'SELECT count(*) AS n FROM "{d_slug(d)}"').n[0]
        assert d.rows == counts[d_slug(d)] == real
    assert counts[d_slug(c)] == counts[d_slug(b)] + 48 and counts[d_slug(b)] < 71_630 + 48


def test_sampled_date_type_that_later_rows_break(svc, session, tmp_path, settings):
    path = tmp_path / "events.db"
    rows = [(f"2024-01-{d % 28 + 1:02d}", d) for d in range(600)] + [("TBD", 600)]
    _sqlite(path, "CREATE TABLE events (d TEXT, v INTEGER)", rows, "events")
    session.sources["ev"] = SampleDb(path, settings, name="ev")
    csv = tmp_path / "days.csv"
    csv.write_text("d,label\n2024-01-01,first\n2024-01-02,second\n")
    session.files.add_file(csv)
    recipe = {"name": "days + events", "kind": "join",
              "inputs": [{"ref": {"source": "files", "table": "days"}}, {"ref": {"source": "ev", "table": "events"}}],
              "keys": [{"left": "d", "right": "d"}], "keep": "left"}
    # the first 500 rows look like dates; "TBD" keeps the copy as text, which a date key can't meet
    for call in (svc.preview, svc.create):
        with pytest.raises(ValueError) as e:
            call(R(recipe))
        assert e.value.messages == ['days.d is a date and events.d is text. Turn on "Ignore case and spaces" '
                                    'or group days by d.']
    assert svc.catalog().columns(R(recipe).inputs[1].ref)["d"] == "text"
    p = svc.preview(R(recipe, normalize=True))  # compared as text it runs
    assert p.match.left_total == 2
    d = svc.create(R(recipe, normalize=True))
    assert d.status == "ok" and d.rows is not None


def test_database_errors_become_recipe_errors(svc, monkeypatch):
    import duckdb

    def boom(*a, **k):
        raise duckdb.ConversionException("Conversion Error: bad value\nLINE 1: SELECT secret_sql")

    monkeypatch.setattr(svc, "_match", boom)
    for call in (svc.preview, svc.create):
        with pytest.raises(ValueError) as e:
            call(R(RECIPE_ORDERS_JOIN_CUSTOMERS))
        assert e.value.messages == ["Couldn't combine these tables: Conversion Error: bad value"]


def test_empty_text_keys_never_match(svc, session, tmp_path, settings):
    path = tmp_path / "codes.db"
    _sqlite(path, "CREATE TABLE lhs (k TEXT, v INTEGER)", [("a", 1), ("", 2), ("b", 3)], "lhs")
    _sqlite(path, "CREATE TABLE rhs (k TEXT, w INTEGER)", [("a", 10), ("", 20), ("  ", 30)], "rhs")
    session.sources["codes"] = SampleDb(path, settings, name="codes")
    recipe = {"name": "codes", "kind": "join", "inputs": [{"ref": {"source": "codes", "table": "lhs"}},
                                                         {"ref": {"source": "codes", "table": "rhs"}}],
              "keys": [{"left": "k", "right": "k"}], "keep": "left"}
    p = svc.preview(R(recipe))
    assert (p.match.left_matched, p.match.right_matched) == (1, 1)
    assert "2 rows have an empty key and won't match." in p.warnings
    p = svc.preview(R(recipe, normalize=True))  # whitespace-only is empty too once trimmed
    assert (p.match.left_matched, p.match.right_matched) == (1, 1)
    assert "3 rows have an empty key and won't match." in p.warnings
    d = svc.create(R(recipe, normalize=True))
    df = combined(svc).query(f'SELECT * FROM "{d_slug(d)}" ORDER BY v')
    assert list(df["w"].fillna(-1)) == [10, -1, -1]


def test_unavailable_source_shows_its_reason(svc, session):
    d = svc.create(R(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    session.sources.pop(DB).close()
    session.unavailable[DB] = "Couldn't connect: database is locked"
    assert svc.list()[0].status == "ok"  # the snapshot still serves
    session.files.execute(f'DROP TABLE snap."{d.snapshots[0].key}"')
    [out] = svc.list()
    assert (out.status, out.problem) == ("broken", "Couldn't connect: database is locked")
    with pytest.raises(ValueError) as e:
        svc.preview(R(RECIPE_ORDERS_JOIN_CUSTOMERS))  # customers was never copied: no types, no snapshot
    assert "Couldn't connect: database is locked" in e.value.messages
    assert not any(m.startswith("Missing input") for m in e.value.messages)


def test_a_slow_database_pull_does_not_hold_up_the_workspace(svc, monkeypatch):
    """The pull for a preview or save runs outside the workspace lock: other previews, the dataset list and saves
    that don't read that table carry on meanwhile, and the locked part then reuses the copy without pulling."""
    db = svc.session.sources[DB]
    svc.create(R(RECIPE_STACK_2025_SHEET_AND_2024_DB, name="saved"))  # so list() has something to show
    entered, gate = threading.Event(), threading.Event()
    real = type(db).query

    def gated(self, sql, limit=None):
        if "customers" in sql:
            entered.set()
            assert gate.wait(10)
        return real(self, sql, limit)

    monkeypatch.setattr(type(db), "query", gated)
    out: dict = {}
    slow = threading.Thread(target=lambda: out.update(slow=svc.preview(R(RECIPE_ORDERS_JOIN_CUSTOMERS))))
    slow.start()
    try:
        assert entered.wait(10)
        quick = threading.Thread(target=lambda: out.update(
            files=svc.preview(R(RECIPE_STACK_2025_SHEET_AND_2024_DB)), listed=svc.list()))
        quick.start()
        quick.join(10)
        assert not quick.is_alive(), "a file preview or the list waited for another preview's pull"
        assert out["files"].row_count > 0 and [d.name for d in out["listed"]] == ["saved"]
    finally:
        gate.set()
        slow.join(20)
    calls = db.calls
    assert out["slow"].row_count > 0
    svc.create(R(RECIPE_ORDERS_JOIN_CUSTOMERS))
    assert db.calls == calls  # the save promoted the preview's copies


def test_refresh_pulls_outside_the_workspace_lock(svc, monkeypatch):
    """A refresh pulls before it takes the workspace lock: previews and the list carry on meanwhile, the locked
    part pulls nothing again, and the dataset still gets the new rows."""
    db = svc.session.sources[DB]
    d = svc.create(R(RECIPE_ORDERS_JOIN_CUSTOMERS))
    entered, gate = threading.Event(), threading.Event()
    real = type(db).query

    def gated(self, sql, limit=None):
        if "customers" in sql:
            entered.set()
            assert gate.wait(10)
        return real(self, sql, limit)

    monkeypatch.setattr(type(db), "query", gated)
    calls = db.calls
    out: dict = {}
    slow = threading.Thread(target=lambda: out.update(refreshed=svc.refresh(d.id)))
    slow.start()
    try:
        assert entered.wait(10)
        quick = threading.Thread(target=lambda: out.update(
            files=svc.preview(R(RECIPE_STACK_2025_SHEET_AND_2024_DB)), listed=svc.list()))
        quick.start()
        quick.join(10)
        assert not quick.is_alive(), "a preview or the list waited for a refresh's pull"
    finally:
        gate.set()
        slow.join(20)
    assert [x.name for x in out["refreshed"]] == [d.name] and out["refreshed"][0].status == "ok"
    assert db.calls - calls == 3  # orders + customers for the refresh (once each), orders 2024 for the preview

from __future__ import annotations

import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import pytest
import sqlglot
from sqlglot import exp

from adsci.combine.recipe import (
    Condition,
    GroupKey,
    Input,
    KeyPair,
    Measure,
    Recipe,
    Summarize,
    TableRef,
)
from adsci.combine.sql import input_select, output_columns, pull_sql, stack_conflicts, view_sql
from adsci.data.identifiers import table_expr
from adsci.data.sql_guard import guard_sql

SAMPLE_DB = Path(__file__).resolve().parents[3] / "sample_data" / "out" / "retail.db"
DB_DIALECTS = ("postgres", "mysql", "sqlite", "tsql", "snowflake", "bigquery")
ALL_DIALECTS = (*DB_DIALECTS, "duckdb")
BUCKETS = ("day", "week", "month", "quarter", "year")


def run_on_sample_sqlite(sql: str) -> pd.DataFrame:
    with closing(sqlite3.connect(f"file:{SAMPLE_DB}?mode=ro", uri=True)) as conn:
        return pd.read_sql_query(sql, conn)


def run_sqlite(setup: list[str], rows: dict[str, list[tuple]], sql: str) -> pd.DataFrame:
    with closing(sqlite3.connect(":memory:")) as conn:
        for stmt in setup:
            conn.execute(stmt)
        for table, values in rows.items():
            conn.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(values[0]))})", values)
        return pd.read_sql_query(sql, conn)


@pytest.fixture
def duck():
    conn = duckdb.connect()
    conn.execute("CREATE SCHEMA combined")
    yield conn
    conn.close()


def T(name: str, source: str = "files") -> TableRef:
    return TableRef(source=source, table=name)


def join_recipe(keys, keep="left", normalize=False, left="orders", right="targets") -> Recipe:
    return Recipe(name="Orders + targets", kind="join", inputs=[Input(ref=T(left)), Input(ref=T(right))],
                  keys=[KeyPair(left=a, right=b) for a, b in keys], keep=keep, normalize=normalize)


def stack_recipe(*tables: str) -> Recipe:
    tables = tables or ("north", "south")
    return Recipe(name="All regions", kind="stack", inputs=[Input(ref=T(t)) for t in tables])


def by_month_region() -> Input:
    return Input(ref=T("orders", "db"),
                 filter=[Condition(column="order_date", op="between", value=["2024-01-01", "2024-12-31"])],
                 summarize=Summarize(by=[GroupKey(column="order_date", bucket="month"), GroupKey(column="region")],
                                     measures=[Measure(column="revenue", agg="sum")]))


# --- pull_sql: pushdown -------------------------------------------------------------------------------


def test_pull_sql_pushdown_sqlite_and_postgres():
    inp = by_month_region()
    for d in ("sqlite", "postgres"):
        sql = pull_sql("orders", inp, d, 200_000)
        assert "GROUP BY" in sql.upper() and "200001" in sql
        assert guard_sql(sql, d, 200_001)
    df = run_on_sample_sqlite(pull_sql("orders", inp, "sqlite", 200_000))
    assert df.shape[0] == 48  # 12 months x 4 regions in 2024
    assert list(df.columns) == ["order_date_month", "region", "revenue"]
    assert sorted(df["order_date_month"].unique()) == [f"2024-{m:02d}" for m in range(1, 13)]
    total = run_on_sample_sqlite(
        "SELECT SUM(revenue) AS t FROM orders WHERE order_date BETWEEN '2024-01-01' AND '2024-12-31'")["t"][0]
    assert df["revenue"].sum() == pytest.approx(total)


def test_pull_sql_caps_at_limit_plus_one():
    inp = Input(ref=T("orders", "db"))
    assert "LIMIT 11" in pull_sql("orders", inp, "postgres", 10)
    assert "TOP 11" in pull_sql("orders", inp, "tsql", 10)
    assert run_on_sample_sqlite(pull_sql("orders", inp, "sqlite", 10)).shape[0] == 11


def test_pull_sql_measures_and_names_on_sqlite():
    inp = Input(ref=T("orders", "db"), summarize=Summarize(
        by=[GroupKey(column="region")],
        measures=[Measure(column="revenue", agg="sum"), Measure(column="revenue", agg="mean"),
                  Measure(column="units", agg="min"), Measure(column="units", agg="max"),
                  Measure(column="order_id", agg="count")]))
    df = run_on_sample_sqlite(pull_sql("orders", inp, "sqlite", 1000)).set_index("region").sort_index()
    assert list(df.columns) == ["revenue", "revenue_mean", "units_min", "units_max", "row_count"]
    ref = run_on_sample_sqlite(
        "SELECT region, SUM(revenue) s, AVG(revenue) a, MIN(units) mn, MAX(units) mx, COUNT(*) n "
        "FROM orders GROUP BY region").set_index("region").sort_index()
    assert df["revenue"].tolist() == pytest.approx(ref["s"].tolist())
    assert df["revenue_mean"].tolist() == pytest.approx(ref["a"].tolist())
    assert df["units_min"].tolist() == ref["mn"].tolist() and df["units_max"].tolist() == ref["mx"].tolist()
    assert df["row_count"].tolist() == ref["n"].tolist() and df["row_count"].sum() == 71630


def test_pull_sql_measures_only_has_no_group_by():
    inp = Input(ref=T("orders", "db"), summarize=Summarize(measures=[Measure(column="revenue", agg="count")]))
    sql = pull_sql("orders", inp, "sqlite", 10)
    assert "GROUP BY" not in sql.upper()
    assert run_on_sample_sqlite(sql)["row_count"].tolist() == [71630]


# --- buckets --------------------------------------------------------------------------------------------

EDGE_DATES = [date(2021, 1, 3), date(2024, 12, 30), date(2024, 2, 29), date(2023, 1, 1), date(2026, 12, 31),
              date(2020, 12, 31), date(2019, 12, 30), date(2024, 6, 15), date(2024, 6, 16), date(2025, 1, 1)]


def _iso_bucket(d: date, bucket: str) -> str:
    iy, iw, _ = d.isocalendar()
    return {"day": d.isoformat(), "week": f"{iy}-W{iw:02d}", "month": d.strftime("%Y-%m"),
            "quarter": f"{d.year}-Q{(d.month - 1) // 3 + 1}", "year": str(d.year)}[bucket]


def _bucket_input(bucket: str, column: str = "d") -> Input:
    return Input(ref=T("ev", "db"), summarize=Summarize(by=[GroupKey(column=column, bucket=bucket)],
                                                         measures=[Measure(column=column, agg="count")]))


def test_iso_week_edge_cases_reference():
    assert _iso_bucket(date(2021, 1, 3), "week") == "2020-W53"
    assert _iso_bucket(date(2024, 12, 30), "week") == "2025-W01"


@pytest.mark.parametrize("bucket", BUCKETS)
def test_buckets_execute_on_sqlite(bucket):
    # dates stored as text, one with a time part (SQLite has no date type)
    values = [(d.isoformat() + (" 13:45:00" if i % 3 == 0 else ""),) for i, d in enumerate(EDGE_DATES)]
    df = run_sqlite(["CREATE TABLE ev (d TEXT)"], {"ev": values}, pull_sql("ev", _bucket_input(bucket), "sqlite", 100))
    got = dict(zip(df[f"d_{bucket}"], df["row_count"], strict=True))
    assert got == Counter(_iso_bucket(d, bucket) for d in EDGE_DATES)


@pytest.mark.parametrize("bucket", BUCKETS)
@pytest.mark.parametrize("coltype", ["DATE", "TIMESTAMP", "VARCHAR"])
def test_buckets_execute_on_duckdb(duck, bucket, coltype):
    duck.execute(f"CREATE TABLE ev (d {coltype})")
    duck.executemany("INSERT INTO ev VALUES (?)", [(d.isoformat(),) for d in EDGE_DATES])
    expected = Counter(_iso_bucket(d, bucket) for d in EDGE_DATES)
    via_select = input_select(table_expr("ev", quote_all=True), _bucket_input(bucket)).sql(dialect="duckdb")
    via_pull = pull_sql("ev", _bucket_input(bucket), "duckdb", 100)
    for sql in (via_select, via_pull):
        rows = duck.execute(sql).fetchall()
        assert dict(rows) == expected


BUCKET_TEXT = {
    "postgres": {"day": "TO_CHAR(CAST(order_date AS DATE), 'YYYY-MM-DD')", "month": "TO_CHAR(CAST(order_date AS DATE), 'YYYY-MM')",
                 "year": "TO_CHAR(CAST(order_date AS DATE), 'YYYY')", "quarter": """TO_CHAR(CAST(order_date AS DATE), 'YYYY-"Q"Q')""",
                 "week": """TO_CHAR(CAST(order_date AS DATE), 'IYYY-"W"IW')"""},
    "mysql": {"day": "DATE_FORMAT(CAST(order_date AS DATE), '%Y-%m-%d')", "month": "DATE_FORMAT(CAST(order_date AS DATE), '%Y-%m')",
              "year": "DATE_FORMAT(CAST(order_date AS DATE), '%Y')",
              "quarter": "CONCAT(YEAR(CAST(order_date AS DATE)), '-Q', QUARTER(CAST(order_date AS DATE)))",
              "week": "DATE_FORMAT(CAST(order_date AS DATE), '%x-W%v')"},
    "tsql": {"day": "FORMAT(CAST(order_date AS DATE), 'yyyy-MM-dd')", "month": "FORMAT(CAST(order_date AS DATE), 'yyyy-MM')",
             "year": "FORMAT(CAST(order_date AS DATE), 'yyyy')",
             "quarter": "CONCAT(YEAR(CAST(order_date AS DATE)), '-Q', DATEPART(QUARTER, CAST(order_date AS DATE)))",
             "week": "DATEPART(ISO_WEEK, CAST(order_date AS DATE))"},
    "snowflake": {"day": "TO_CHAR(CAST(order_date AS DATE), 'yyyy-mm-DD')", "month": "TO_CHAR(CAST(order_date AS DATE), 'yyyy-mm')",
                  "year": "TO_CHAR(CAST(order_date AS DATE), 'yyyy')", "quarter": "QUARTER(CAST(order_date AS DATE))",
                  "week": "CAST(YEAROFWEEKISO(CAST(order_date AS DATE)) AS VARCHAR) || '-W' || "
                          "LPAD(CAST(WEEKISO(CAST(order_date AS DATE)) AS VARCHAR), 2, '0')"},
    "bigquery": {"day": "FORMAT_DATE('%F', CAST(order_date AS DATE))", "month": "FORMAT_DATE('%Y-%m', CAST(order_date AS DATE))",
                 "year": "FORMAT_DATE('%Y', CAST(order_date AS DATE))", "quarter": "FORMAT_DATE('%Y-Q%Q', CAST(order_date AS DATE))",
                 "week": "FORMAT_DATE('%G-W%V', CAST(order_date AS DATE))"},
}


@pytest.mark.parametrize("dialect", list(BUCKET_TEXT))
@pytest.mark.parametrize("bucket", BUCKETS)
def test_bucket_text_per_dialect(dialect, bucket):
    sql = pull_sql("orders", _bucket_input(bucket, "order_date"), dialect, 10)
    assert BUCKET_TEXT[dialect][bucket] in sql
    assert guard_sql(sql, dialect, 11)
    tree = sqlglot.parse_one(sql, read=dialect)
    assert [s.alias_or_name for s in tree.selects] == [f"order_date_{bucket}", "row_count"]
    group = tree.args["group"].expressions
    assert len(group) == 1 and group[0] == tree.selects[0].this  # grouped by the bucket expression itself


# --- filters --------------------------------------------------------------------------------------------


def _count(filters: list[Condition], col_types=None) -> int:
    inp = Input(ref=T("orders", "db"), filter=filters)
    return run_on_sample_sqlite(f"SELECT COUNT(*) AS n FROM ({pull_sql('orders', inp, 'sqlite', 10**6, col_types)})")["n"][0]


def _ref(where: str) -> int:
    return run_on_sample_sqlite(f"SELECT COUNT(*) AS n FROM orders WHERE {where}")["n"][0]


def test_filters_execute_on_sqlite():
    C = Condition
    assert _count([C(column="region", op="=", value="North")]) == _ref("region = 'North'")
    assert _count([C(column="region", op="!=", value="North")]) == _ref("region <> 'North'")
    assert _count([C(column="region", op="in", value=["North", "South"])]) == _ref("region IN ('North', 'South')")
    assert _count([C(column="revenue", op=">", value=100)]) == _ref("revenue > 100")
    assert _count([C(column="revenue", op=">=", value="100.5")]) == _ref("revenue >= 100.5")
    assert _count([C(column="units", op="<", value=-1)]) == 0
    assert _count([C(column="units", op="<=", value=2)]) == _ref("units <= 2")
    assert _count([C(column="order_date", op="between", value=["2024-03-01", "2024-03-31T23:59:59"])]) \
        == _ref("order_date BETWEEN '2024-03-01' AND '2024-03-31'")
    assert _count([C(column="order_date", op=">=", value="2025-12-01")]) == _ref("order_date >= '2025-12-01'")
    assert _count([C(column="region", op="contains", value="NOR")]) == _ref("region = 'North'")
    assert _count([C(column="region", op="not_empty")]) == 71630
    assert _count([C(column="region", op="is_empty")]) == 0
    both = [C(column="region", op="=", value="North"), C(column="units", op=">", value=2)]
    assert _count(both) == _ref("region = 'North' AND units > 2")


def test_filters_use_column_types_when_given():
    C = Condition
    # a bool column given as the string "true" binds as TRUE, not as the text 'true'
    assert _count([C(column="promo", op="=", value="true")], {"promo": "bool"}) == _ref("promo = 1")
    # a date column compares by date, so equality ignores how the value is written
    assert _count([C(column="order_date", op="=", value="2024-01-05T00:00:00Z")], {"order_date": "date"}) \
        == _ref("order_date = '2024-01-05'")
    # a text column keeps a number-looking value as text
    sql = pull_sql("t", Input(ref=T("t", "db"), filter=[C(column="zip", op="=", value="007")]), "postgres", 5,
                   {"zip": "text"})
    assert "zip = '007'" in sql
    sql = pull_sql("t", Input(ref=T("t", "db"), filter=[C(column="n", op="in", value=["1", 2.5])]), "bigquery", 5,
                   {"n": "number"})
    assert "n IN (1, 2.5)" in sql


def test_empty_filters_on_duckdb(duck):
    duck.execute("CREATE TABLE e (s VARCHAR, n INTEGER)")
    duck.executemany("INSERT INTO e VALUES (?, ?)", [(None, None), ("", 1), ("  ", 2), ("x", 3)])
    src = table_expr("e", quote_all=True)

    def rows(cond: Condition, col_types=None):
        sql = input_select(src, Input(ref=T("e"), filter=[cond]), col_types).sql(dialect="duckdb")
        return sorted(duck.execute(sql).fetchall(), key=str)

    assert len(rows(Condition(column="s", op="is_empty"))) == 3
    assert rows(Condition(column="s", op="not_empty")) == [("x", 3)]
    assert len(rows(Condition(column="n", op="is_empty"))) == 1
    assert len(rows(Condition(column="n", op="is_empty"), {"n": "number"})) == 1
    assert len(rows(Condition(column="n", op="not_empty"), {"n": "number"})) == 3


LIKE_VALUES = ["a%b", "axb", "a_b", "A%B", "a!b", "a\\b", "it's"]


@pytest.mark.parametrize(("needle", "expected"), [
    ("%", {"a%b", "A%B"}), ("_", {"a_b"}), ("!", {"a!b"}), ("a%B", {"a%b", "A%B"}), ("\\", {"a\\b"}),
    ("x", {"axb"}), ("'", {"it's"}), ("AXB", {"axb"}),
])
def test_contains_escapes_wildcards(duck, needle, expected):
    duck.execute("CREATE TABLE w (s VARCHAR)")
    duck.executemany("INSERT INTO w VALUES (?)", [(v,) for v in LIKE_VALUES])
    inp = Input(ref=T("w", "db"), filter=[Condition(column="s", op="contains", value=needle)])
    assert {r[0] for r in duck.execute(pull_sql("w", inp, "duckdb", 100)).fetchall()} == expected
    got = run_sqlite(["CREATE TABLE w (s TEXT)"], {"w": [(v,) for v in LIKE_VALUES]}, pull_sql("w", inp, "sqlite", 100))
    assert set(got["s"]) == expected


@pytest.mark.parametrize("bad", [10**400, "1e999", float("nan"), "abc"])
def test_invalid_numbers_are_refused(bad):
    inp = Input(ref=T("orders", "db"), filter=[Condition(column="revenue", op=">", value=bad)])
    with pytest.raises(ValueError):
        pull_sql("orders", inp, "postgres", 10)


def test_unknown_dialect_is_refused():
    with pytest.raises(ValueError):
        pull_sql("orders", Input(ref=T("orders", "db")), "oracle", 10)


# --- hostile names and values ---------------------------------------------------------------------------


def test_hostile_identifiers_and_values():
    inp = Input(ref=TableRef(source="db", table='or"ders'), filter=[Condition(column='re"gion', op="=", value="'; DROP TABLE x; --")])
    sql = pull_sql('or"ders', inp, "postgres", 10)
    # value stays a literal: the only place the text appears is inside the one escaped string literal
    assert "DROP TABLE x" not in sql.replace("'''; DROP TABLE x; --'", "")
    statements = sqlglot.parse(sql, read="postgres")
    assert len(statements) == 1 and not list(statements[0].find_all(exp.Drop))
    assert "'; DROP TABLE x; --" in {lit.this for lit in statements[0].find_all(exp.Literal)}
    assert guard_sql(sql, "postgres", 11)


HOSTILE_COL = 'x"; DROP TABLE t; --`]'
HOSTILE_VAL = "a' OR '1'='1'; DELETE FROM t; --\\"


@pytest.mark.parametrize("dialect", ALL_DIALECTS)
def test_hostile_names_stay_identifiers_and_values_stay_literals(dialect):
    inp = Input(
        ref=T("t", "db"),
        filter=[Condition(column=HOSTILE_COL, op="=", value=HOSTILE_VAL),
                Condition(column=HOSTILE_COL, op="in", value=[HOSTILE_VAL, "b"]),
                Condition(column=HOSTILE_COL, op="contains", value="zz' --")],
        summarize=Summarize(by=[GroupKey(column=HOSTILE_COL)], measures=[Measure(column=HOSTILE_COL, agg="max")]),
    )
    sql = pull_sql('sch"ema.ta`ble]', inp, dialect, 10)
    tree = sqlglot.parse_one(sql, read=dialect)
    assert isinstance(tree, exp.Select)
    assert {c.name for c in tree.find_all(exp.Column)} == {HOSTILE_COL}
    assert [(t.db, t.name) for t in tree.find_all(exp.Table)] == [('sch"ema', "ta`ble]")]
    strings = {lit.this for lit in tree.find_all(exp.Literal) if lit.is_string}
    assert HOSTILE_VAL in strings or HOSTILE_VAL.replace("\\", "\\\\") in strings
    assert not list(tree.find_all(exp.Delete, exp.Drop, exp.Or))
    assert guard_sql(sql, dialect, 11)


def test_hostile_value_round_trips_through_sqlite():
    df = run_sqlite(["CREATE TABLE t (s TEXT)"], {"t": [(HOSTILE_VAL,), ("other",)]},
                    pull_sql("t", Input(ref=T("t", "db"), filter=[Condition(column="s", op="=", value=HOSTILE_VAL)]), "sqlite", 10))
    assert df["s"].tolist() == [HOSTILE_VAL]


@pytest.mark.parametrize("dialect", ALL_DIALECTS)
def test_every_op_and_bucket_passes_the_guard(dialect):
    C = Condition
    inp = Input(
        ref=T("orders", "db"),
        filter=[C(column="region", op="=", value="drop table x"), C(column="region", op="!=", value="update"),
                C(column="revenue", op=">", value=1), C(column="revenue", op=">=", value="2"),
                C(column="revenue", op="<", value=3.5), C(column="units", op="<=", value=-4),
                C(column="order_date", op="between", value=["2024-01-01", "2024-12-31"]),
                C(column="region", op="in", value=["delete", "North"]), C(column="region", op="contains", value="insert"),
                C(column="channel", op="is_empty"), C(column="channel", op="not_empty"), C(column="promo", op="=", value=True)],
        summarize=Summarize(by=[GroupKey(column="order_date", bucket=b) for b in BUCKETS] + [GroupKey(column="region")],
                            measures=[Measure(column="revenue", agg=a) for a in ("sum", "mean", "min", "max", "count")]),
    )
    sql = pull_sql("orders", inp, dialect, 5)
    assert guard_sql(sql, dialect, 6)


# --- output columns and views ---------------------------------------------------------------------------


def test_output_columns_rules():
    assert output_columns(join_recipe(keys=[("order_date_month", "month"), ("region", "region")]),
                          [["order_date_month", "region", "revenue"], ["month", "region", "revenue_target", "region_note"]], "targets") \
        == ["order_date_month", "region", "revenue", "revenue_target", "region_note"]
    assert "targets_revenue" in output_columns(join_recipe(keys=[("id", "id")]), [["id", "revenue"], ["id", "revenue"]], "targets")
    assert output_columns(stack_recipe(), [["a", "b"], ["a", "c"]], "") == ["a", "b", "c", "source_table"]


def test_output_columns_normalize_and_dedupe():
    cols = output_columns(join_recipe(keys=[("ID", "id")]),
                          [["ID", "Revenue", "revenue"], ["id", "revenue", "targets_revenue", "Order Date"]], "Targets 2025")
    assert cols == ["id", "revenue", "revenue_2", "targets_2025_revenue", "targets_revenue", "order_date"]
    assert output_columns(stack_recipe("a", "b"), [["Order Date", "source_table"], ["order_date"]], "") \
        == ["order_date", "source_table", "source_table_2"]


def _make(duck, name: str, ddl: str, rows: list[tuple]) -> exp.Table:
    quoted = '"' + name.replace('"', '""') + '"'
    duck.execute(f"CREATE TABLE {quoted} ({ddl})")
    if rows:
        duck.executemany(f'INSERT INTO {quoted} VALUES ({", ".join("?" * len(rows[0]))})', rows)
    return table_expr(name, quote_all=True)


@pytest.fixture
def orders_targets(duck):
    left = _make(duck, "l", "order_date_month VARCHAR, region VARCHAR, revenue DOUBLE",
                 [("2024-01", "North", 10.0), ("2024-01", "South", 20.0), ("2024-02", "North", 30.0)])
    right = _make(duck, "r", "month VARCHAR, region VARCHAR, revenue_target DOUBLE, region_note VARCHAR",
                  [("2024-01", "North", 11.0, "n"), ("2024-03", "West", 99.0, "w")])
    cols = [["order_date_month", "region", "revenue"], ["month", "region", "revenue_target", "region_note"]]
    return duck, [left, right], cols


@pytest.mark.parametrize(("keep", "n_rows", "join_word"), [("matches", 1, "INNER JOIN"), ("left", 3, "LEFT JOIN"),
                                                           ("all", 4, "FULL OUTER JOIN")])
def test_view_sql_join(orders_targets, keep, n_rows, join_word):
    duck, sides, cols = orders_targets
    recipe = join_recipe(keys=[("order_date_month", "month"), ("region", "region")], keep=keep)
    sql = view_sql(recipe, sides, cols, "targets")
    assert sql.startswith('CREATE OR REPLACE VIEW combined."orders_targets" AS SELECT')
    assert join_word in sql
    duck.execute(sql)
    df = duck.sql('SELECT * FROM combined."orders_targets"').df()
    assert list(df.columns) == output_columns(recipe, cols, "targets")
    assert len(df) == n_rows
    match = df[(df["order_date_month"] == "2024-01") & (df["region"] == "North")]
    assert match["revenue_target"].tolist() == [11.0] and match["region_note"].tolist() == ["n"]
    if keep == "all":  # right-only rows keep their key through COALESCE
        assert "COALESCE" in sql
        assert set(zip(df["order_date_month"], df["region"], strict=True)) >= {("2024-03", "West")}


def test_view_sql_join_renames_clashing_right_columns(duck):
    left = _make(duck, "a", "id INTEGER, revenue DOUBLE", [(1, 5.0), (2, 6.0)])
    right = _make(duck, "b", "id INTEGER, revenue DOUBLE", [(1, 7.0)])
    recipe = join_recipe(keys=[("id", "id")])
    duck.execute(view_sql(recipe, [left, right], [["id", "revenue"], ["id", "revenue"]], "targets"))
    rows = duck.sql('SELECT * FROM combined."orders_targets" ORDER BY id').fetchall()
    assert duck.sql('SELECT * FROM combined."orders_targets"').columns == ["id", "revenue", "targets_revenue"]
    assert rows == [(1, 5.0, 7.0), (2, 6.0, None)]


def test_normalized_key_compare(duck):
    left = _make(duck, "l", "k INTEGER, a VARCHAR", [(7, "seven"), (8, "eight")])
    right = _make(duck, "r", "k VARCHAR, b VARCHAR", [(" 7 ", "match"), ("X", "right only")])
    cols = [["k", "a"], ["k", "b"]]
    sql = view_sql(join_recipe(keys=[("k", "k")], keep="matches", normalize=True), [left, right], cols, "r")
    assert "LOWER(TRIM(CAST(" in sql.upper()
    duck.execute(sql)
    assert duck.sql('SELECT k, a, b FROM combined."orders_targets"').fetchall() == [(7, "seven", "match")]
    # keep=all with normalize: the coalesced key is text on both sides, so mixed types don't break the view
    duck.execute(view_sql(join_recipe(keys=[("k", "k")], keep="all", normalize=True), [left, right], cols, "r"))
    rows = duck.sql('SELECT k, a, b FROM combined."orders_targets" ORDER BY a NULLS LAST').fetchall()
    assert rows == [("8", "eight", None), ("7", "seven", "match"), ("X", None, "right only")]


def test_view_sql_stack(duck):
    a = _make(duck, "a", "a INTEGER, b VARCHAR", [(1, "x")])
    b = _make(duck, "b", "a INTEGER, c DATE", [(2, "2024-01-31")])
    c = _make(duck, "c", '"A" VARCHAR', [("three",)])
    recipe = stack_recipe("north", "south", "it's east")
    cols = [["a", "b"], ["a", "c"], ["A"]]
    types = [{"a": "number", "b": "text"}, {"a": "number", "c": "date"}, {"A": "text"}]
    assert stack_conflicts(cols, types) == ["a"]
    sql = view_sql(recipe, [a, b, c], cols, "", types)
    assert "UNION ALL BY NAME" in sql and sql.startswith('CREATE OR REPLACE VIEW combined."all_regions" AS')
    duck.execute(sql)
    rel = duck.sql('SELECT * FROM combined."all_regions" ORDER BY source_table')
    assert rel.columns == ["a", "b", "c", "source_table"] == output_columns(recipe, cols, "")
    assert dict(zip(rel.columns, rel.types, strict=True))["a"] == "VARCHAR"  # number vs text -> text
    assert rel.fetchall() == [("three", None, None, "it's east"), ("1", "x", None, "north"),
                              ("2", None, date(2024, 1, 31), "south")]


def test_view_sql_stack_without_conflicts_keeps_types(duck):
    a = _make(duck, "a", "a INTEGER", [(1,)])
    b = _make(duck, "b", "a INTEGER", [(2,)])
    types = [{"a": "number"}, {"a": "number"}]
    assert stack_conflicts([["a"], ["a"]], types) == []
    duck.execute(view_sql(stack_recipe(), [a, b], [["a"], ["a"]], "", types))
    rel = duck.sql('SELECT a FROM combined."all_regions" ORDER BY a')
    assert rel.types == ["INTEGER"] and rel.fetchall() == [(1,), (2,)]


def test_view_sql_over_input_selects(duck):
    _make(duck, "orders", "order_date DATE, region VARCHAR, revenue DOUBLE",
          [("2024-01-05", "North", 1.0), ("2024-01-20", "North", 2.0), ("2024-02-01", "South", 4.0), ("2023-12-31", "North", 8.0)])
    _make(duck, "targets", "month VARCHAR, region VARCHAR, revenue_target DOUBLE",
          [("2024-01", "north ", 2.5), ("2024-02", "South", 5.0)])
    left_inp = Input(ref=T("orders"), filter=[Condition(column="order_date", op=">=", value="2024-01-01")],
                     summarize=Summarize(by=[GroupKey(column="order_date", bucket="month"), GroupKey(column="region")],
                                         measures=[Measure(column="revenue", agg="sum")]))
    right_inp = Input(ref=T("targets"))
    recipe = Recipe(name="Orders vs targets", kind="join", inputs=[left_inp, right_inp], normalize=True, keep="matches",
                    keys=[KeyPair(left="order_date_month", right="month"), KeyPair(left="region", right="region")])
    sides = [input_select(table_expr("orders", quote_all=True), left_inp), input_select(table_expr("targets", quote_all=True), right_inp)]
    cols = [["order_date_month", "region", "revenue"], ["month", "region", "revenue_target"]]
    duck.execute(view_sql(recipe, sides, cols, "targets"))
    rows = duck.sql('SELECT * FROM combined."orders_vs_targets" ORDER BY 1').fetchall()
    assert rows == [("2024-01", "North", 3.0, 2.5), ("2024-02", "South", 4.0, 5.0)]


def test_view_sql_hostile_names(duck):
    left = _make(duck, 'l"; DROP TABLE x; --', '"we""ird" INTEGER, "v" INTEGER', [(1, 2)])
    right = _make(duck, "r", '"we""ird" INTEGER, "v" INTEGER', [(1, 3)])
    recipe = Recipe(name="'; DROP TABLE x; --", kind="join", inputs=[Input(ref=T("l")), Input(ref=T("r"))],
                    keys=[KeyPair(left='we"ird', right='we"ird')])
    sql = view_sql(recipe, [left, right], [['we"ird', "v"], ['we"ird', "v"]], 'r"; DROP TABLE y; --')
    statements = sqlglot.parse(sql, read="duckdb")
    assert len(statements) == 1 and isinstance(statements[0], exp.Create)
    duck.execute(sql)
    assert duck.sql('SELECT * FROM combined."drop_table_x"').fetchall() == [(1, 2, 3)]
    assert duck.sql('SELECT * FROM combined."drop_table_x"').columns == ["we_ird", "v", "r_drop_table_y_v"]


def test_niladic_function_column_names_are_quoted_in_pulls():
    inp = Input(ref=T("events", "db"), filter=[Condition(column="current_timestamp", op="not_empty")],
                summarize=Summarize(by=[GroupKey(column="localtimestamp")], measures=[Measure(column="session_user", agg="count")]))
    sql = pull_sql("events", inp, "postgres", 10)
    for name in ("current_timestamp", "localtimestamp"):
        assert f'"{name}"' in sql


def test_contains_escapes_brackets_on_sql_server_only():
    inp = Input(ref=T("w", "db"), filter=[Condition(column="s", op="contains", value="a[b]")])
    assert "'%a![b]%'" in pull_sql("w", inp, "tsql", 10)  # SQL Server reads [b] as a character class
    assert "'%a[b]%'" in pull_sql("w", inp, "postgres", 10)
    got = run_sqlite(["CREATE TABLE w (s TEXT)"], {"w": [("a[b]",), ("ab",)]}, pull_sql("w", inp, "sqlite", 100))
    assert list(got["s"]) == ["a[b]"]

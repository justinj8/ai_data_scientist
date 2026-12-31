from __future__ import annotations

import shutil
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from adsci.app.store import WorkspaceStore
from adsci.combine.recipe import Condition, GroupKey, Input, Measure, Summarize, TableRef
from adsci.combine.snapshots import PREVIEW_CACHE, SnapshotManager, snapshot_key
from adsci.combine.source import CombinedDataSource
from adsci.data.databases import ConnectionConfig, SQLAlchemyDataSource
from adsci.data.files import FileDataSource
from adsci.data.sql_guard import UnsafeSQLError

SAMPLE_DB = Path(__file__).resolve().parents[3] / "sample_data" / "out" / "retail.db"

ORDERS_RAW = Input(ref=TableRef(source="db", table="orders"))
ORDERS_2024_BY_MONTH_REGION = Input(
    ref=TableRef(source="db", table="orders"),
    filter=[Condition(column="order_date", op="between", value=["2024-01-01", "2024-12-31"])],
    summarize=Summarize(by=[GroupKey(column="order_date", bucket="month"), GroupKey(column="region")],
                        measures=[Measure(column="revenue", agg="sum")]),
)


class CountingSource(SQLAlchemyDataSource):
    """The sample SQLite database as a source that counts its queries and can be told to fail."""

    def __init__(self, path: Path, settings, password: str | None = None) -> None:
        cfg = ConnectionConfig(engine="sqlite", database=str(path),
                               password=SecretStr(password) if password else None)
        super().__init__("db", cfg, settings)
        self.calls = 0
        self._error: str | None = None

    def fail_with(self, message: str) -> None:
        self._error = message

    def query(self, sql: str, limit: int | None = None):
        self.calls += 1
        if self._error:
            raise RuntimeError(self._error)
        return super().query(sql, limit)


@pytest.fixture
def db_path(tmp_path):
    p = tmp_path / "retail.db"
    shutil.copy(SAMPLE_DB, p)
    return p


@pytest.fixture
def files(tmp_path):
    f = FileDataSource("files", tmp_path / "ws" / "files.duckdb")
    yield f
    f.close()


@pytest.fixture
def store(tmp_path):
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    st.create("W", wid="W")
    return st


@pytest.fixture
def sqlite_src(db_path, settings):
    src = CountingSource(db_path, settings)
    yield src
    src.close()


@pytest.fixture
def flaky_src(db_path, settings):
    src = CountingSource(db_path, settings, password="hunter2")
    yield src
    src.close()


def _snap_tables(files: FileDataSource) -> set[str]:
    rows = files.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'snap'")
    return {r[0] for r in rows}


def _temp_tables(files: FileDataSource) -> set[str]:
    rows = files.execute("SELECT table_name FROM information_schema.tables WHERE table_catalog = 'temp'")
    return {r[0] for r in rows}


def test_key_shape_and_stability():
    k = snapshot_key("db", ORDERS_2024_BY_MONTH_REGION)
    assert k.startswith("db__orders__") and len(k.rsplit("__", 1)[1]) == 12
    same = Input.model_validate_json(ORDERS_2024_BY_MONTH_REGION.model_dump_json())
    assert snapshot_key("db", same) == k
    assert snapshot_key("db", ORDERS_RAW) != k  # the filter and summary are part of the key
    assert snapshot_key("other", ORDERS_2024_BY_MONTH_REGION) != k


def test_ensure_pulls_once_and_promotes(files, sqlite_src, store):
    m = SnapshotManager(files, store, "W", cap=200_000)
    a = m.ensure("db", sqlite_src, ORDERS_2024_BY_MONTH_REGION, preview=True)
    assert a.key in _temp_tables(files) and a.key not in _snap_tables(files) and store.snapshots("W") == {}
    again = m.ensure("db", sqlite_src, ORDERS_2024_BY_MONTH_REGION, preview=True)
    b = m.ensure("db", sqlite_src, ORDERS_2024_BY_MONTH_REGION, preview=False)  # promoted, no second pull
    assert sqlite_src.calls == 1 and a.rows == again.rows == b.rows == 48 and not b.truncated
    assert b.total_rows == 48 and b.source == "db" and b.table == "orders" and b.error is None
    assert b.key in _snap_tables(files) and b.key not in _temp_tables(files)
    assert set(store.snapshots("W")) == {b.key}
    df = files.fetch_df(f"SELECT * FROM {m.table(b.key).sql(dialect='duckdb')} ORDER BY 1, 2")
    assert list(df.columns) == ["order_date_month", "region", "revenue"] and df.shape == (48, 3)
    # a preview after saving reads the saved snapshot
    assert m.ensure("db", sqlite_src, ORDERS_2024_BY_MONTH_REGION, preview=True).rows == 48
    assert sqlite_src.calls == 1


def test_saved_snapshot_survives_reopen(tmp_path, sqlite_src, store):
    path = tmp_path / "reopen.duckdb"
    first = FileDataSource("files", path)
    info = SnapshotManager(first, store, "W").ensure("db", sqlite_src, ORDERS_2024_BY_MONTH_REGION, preview=False)
    first.close()
    reopened = FileDataSource("files", path)
    try:
        m = SnapshotManager(reopened, store, "W")
        assert m.info(info.key) == info
        assert m.ensure("db", sqlite_src, ORDERS_2024_BY_MONTH_REGION, preview=False) == info
        assert sqlite_src.calls == 1
    finally:
        reopened.close()


def test_truncation_marks_partial(files, sqlite_src, store):
    info = SnapshotManager(files, store, "W", cap=1000).ensure("db", sqlite_src, ORDERS_RAW, preview=False)
    assert info.truncated and info.rows == 1000 and info.total_rows is None
    assert files.execute(f"SELECT count(*) FROM snap.\"{info.key}\"")[0][0] == 1000


def test_preview_cache_keeps_eight(files, sqlite_src, store):
    m = SnapshotManager(files, store, "W")
    keys = []
    for month in range(1, PREVIEW_CACHE + 2):  # nine distinct filters
        inp = Input(ref=TableRef(source="db", table="orders"),
                    filter=[Condition(column="order_date", op=">=", value=f"2024-{month:02d}-01")],
                    summarize=Summarize(by=[GroupKey(column="region")], measures=[Measure(column="units", agg="sum")]))
        keys.append(m.ensure("db", sqlite_src, inp, preview=True).key)
    assert PREVIEW_CACHE == 8 and _temp_tables(files) == set(keys[1:])
    assert m.info(keys[0]) is None and m.info(keys[-1]).rows == 4


def test_refresh_updates_data_and_views(files, sqlite_src, store, db_path):
    m = SnapshotManager(files, store, "W")
    first = m.ensure("db", sqlite_src, ORDERS_RAW, preview=False)
    files.execute(f'CREATE VIEW combined."v" AS SELECT * FROM {m.table(first.key).sql(dialect="duckdb")}')
    with closing(sqlite3.connect(db_path)) as c:
        c.execute("DELETE FROM orders WHERE order_date >= '2025-01-01'")
        c.commit()
        left = c.execute("SELECT count(*) FROM orders").fetchone()[0]
    again = m.refresh(first.key, sqlite_src, ORDERS_RAW)
    assert again.error is None and again.rows == left < first.rows and again.taken_at >= first.taken_at
    assert m.info(first.key) == again and store.snapshots("W")[first.key]["rows"] == left
    assert CombinedDataSource(files).query('SELECT count(*) AS n FROM "v"')["n"][0] == left


def test_refresh_failure_keeps_snapshot(files, flaky_src, store):
    m = SnapshotManager(files, store, "W")
    first = m.ensure("db", flaky_src, ORDERS_RAW, preview=False)
    flaky_src.fail_with("password authentication failed for user analyst: secret=hunter2")
    again = m.refresh(first.key, flaky_src, ORDERS_RAW)
    assert again.error and "hunter2" not in again.error and "password authentication failed" in again.error
    assert m.info(first.key).rows == first.rows and m.info(first.key).error is None
    assert again.taken_at == first.taken_at
    assert files.execute(f"SELECT count(*) FROM snap.\"{first.key}\"")[0][0] == first.rows


def test_refresh_rejects_a_key_from_another_input(files, sqlite_src, store):
    m = SnapshotManager(files, store, "W")
    info = m.ensure("db", sqlite_src, ORDERS_RAW, preview=False)
    with pytest.raises(ValueError):
        m.refresh(info.key, sqlite_src, ORDERS_2024_BY_MONTH_REGION)


def test_gc_drops_unreferenced(files, sqlite_src, store):
    m = SnapshotManager(files, store, "W")
    keep = m.ensure("db", sqlite_src, ORDERS_2024_BY_MONTH_REGION, preview=False)
    drop = m.ensure("db", sqlite_src, ORDERS_RAW, preview=False)
    files.execute('CREATE TABLE snap."db__stray__000000000000" AS SELECT 1 AS a')  # no store row
    m.gc({keep.key})
    assert _snap_tables(files) == {keep.key} and set(store.snapshots("W")) == {keep.key}
    assert m.info(drop.key) is None and m.info(keep.key) == keep


def test_hostile_source_name_stays_an_identifier(files, sqlite_src, store):
    name = 'db"; DROP TABLE snap.x; --'
    m = SnapshotManager(files, store, "W")
    info = m.ensure(name, sqlite_src, ORDERS_2024_BY_MONTH_REGION, preview=False)
    assert info.key.startswith(name) and info.key in _snap_tables(files) and info.rows == 48
    m.gc(set())
    assert _snap_tables(files) == set()


def test_combined_source_lists_only_views_and_guards(files):
    files.execute('CREATE VIEW combined."x" AS SELECT 1 AS a')
    files.execute('CREATE TABLE snap."s" AS SELECT 1 AS a')
    files.execute('CREATE TABLE main."t" AS SELECT 1 AS a')
    src = CombinedDataSource(files)
    assert src.name == "combined" and src.dialect == "duckdb"
    [x] = src.schema()
    assert x.name == "x" and x.row_count == 1 and [c.name for c in x.columns] == ["a"]
    assert src.query("SELECT * FROM x").shape == (1, 1)
    with pytest.raises(UnsafeSQLError):
        src.query("DROP VIEW x")
    with pytest.raises(Exception):  # noqa: B017 - DuckDB's own permission error
        src.query("SELECT * FROM read_csv_auto('/etc/hosts')")
    src.test_connection()
    src.close()
    assert files.execute("SELECT count(*) FROM combined.x")[0][0] == 1  # the files connection stays open


def test_combined_source_uses_the_files_row_limits(tmp_path):
    files = FileDataSource("files", tmp_path / "l.duckdb", row_limit=10, max_limit=30)
    files.execute('CREATE VIEW combined."r" AS SELECT * FROM range(50) t(i)')
    src = CombinedDataSource(files)
    assert len(src.query('SELECT * FROM "r"')) == 10 and len(src.query('SELECT * FROM "r"', limit=20)) == 20
    assert len(src.query('SELECT * FROM "r"', limit=1000)) == 30
    src.close()
    files.close()


class GatedSource(CountingSource):
    """Pulls of ``orders`` wait at a gate until the test opens it."""

    def __init__(self, path: Path, settings) -> None:
        super().__init__(path, settings)
        self.entered = threading.Event()
        self.gate = threading.Event()

    def query(self, sql: str, limit: int | None = None):
        if "orders" in sql:
            self.entered.set()
            assert self.gate.wait(10), "the gate was never opened"
        return super().query(sql, limit)


@pytest.fixture
def gated_src(db_path, settings):
    src = GatedSource(db_path, settings)
    yield src
    src.gate.set()
    src.close()


CUSTOMERS_RAW = Input(ref=TableRef(source="db", table="customers"))


def test_a_slow_pull_holds_up_only_its_own_input(files, gated_src, store):
    m = SnapshotManager(files, store, "W")
    results: list = []
    slow = [threading.Thread(target=lambda: results.append(m.ensure("db", gated_src, ORDERS_RAW, preview=True)))
            for _ in range(2)]  # two asks for the same input
    for t in slow:
        t.start()
    assert gated_src.entered.wait(5)
    other = threading.Thread(target=lambda: results.append(m.ensure("db", gated_src, CUSTOMERS_RAW, preview=True)))
    other.start()
    other.join(5)
    assert not other.is_alive(), "a pull of another table waited for the slow one"
    assert m.info(snapshot_key("db", CUSTOMERS_RAW)) is not None
    gated_src.gate.set()
    for t in slow:
        t.join(10)
    assert len(results) == 3 and gated_src.calls == 2  # orders was pulled once for both asks, customers once


def test_pinned_previews_are_not_evicted(files, sqlite_src, store):
    m = SnapshotManager(files, store, "W")
    first = m.ensure("db", sqlite_src, ORDERS_RAW, preview=True).key
    with m.pinned([first]):
        for month in range(1, PREVIEW_CACHE + 2):
            inp = Input(ref=TableRef(source="db", table="orders"),
                        filter=[Condition(column="order_date", op=">=", value=f"2024-{month:02d}-01")])
            m.ensure("db", sqlite_src, inp, preview=True)
        assert first in _temp_tables(files) and m.info(first) is not None
    later = Input(ref=TableRef(source="db", table="orders"),
                  filter=[Condition(column="order_date", op=">=", value="2025-01-01")])
    m.ensure("db", sqlite_src, later, preview=True)  # unpinned now: the oldest copies go
    assert first not in _temp_tables(files) and len(_temp_tables(files)) == PREVIEW_CACHE

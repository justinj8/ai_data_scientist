"""The ``combined`` data source: combined-dataset views (schema ``combined`` of the workspace DuckDB) as tables."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from typing import Literal

import duckdb
import pandas as pd

from adsci.combine.sql import VIEW_SCHEMA
from adsci.data.base import ColumnInfo, TableInfo
from adsci.data.files import FileDataSource
from adsci.data.identifiers import ident
from adsci.data.sql_guard import guard_sql

COMBINED_SOURCE = "combined"


class CombinedDataSource:
    """Reads the views through its own cursor whose search path is ``combined``, so ``SELECT * FROM "x"`` finds
    the dataset ``x``. Queries are guarded like the files source's and share its limits, timeout and lock.

    ``row_counts`` returns view name -> row count as cached when each dataset was saved or refreshed, so listing
    the schema never counts rows under the shared lock. Without it, rows are counted (tests, tools)."""

    kind: Literal["combined"] = "combined"  # local DuckDB views; the data map and briefing tell them apart by kind
    dialect = "duckdb"

    def __init__(self, files: FileDataSource, name: str = COMBINED_SOURCE,
                 row_counts: Callable[[], Mapping[str, int | None]] | None = None) -> None:
        self.name = name
        self._files = files
        self._row_counts = row_counts
        self.row_limit = files.row_limit
        self.max_limit = files.max_limit
        self.timeout_s = files.timeout_s
        self._cur = files.cursor()
        with files.lock:
            self._cur.execute(f"SET search_path = '{VIEW_SCHEMA}'")

    def schema(self) -> list[TableInfo]:
        with self._files.lock:
            views = [r[0] for r in self._cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_catalog = current_database() "
                "AND table_schema = ? AND table_type = 'VIEW' ORDER BY table_name", [VIEW_SCHEMA]
            ).fetchall()]
            cols = self._cur.execute(
                "SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
                "WHERE table_catalog = current_database() AND table_schema = ? ORDER BY table_name, ordinal_position",
                [VIEW_SCHEMA],
            ).fetchall()
            tables = {v: TableInfo(name=v, columns=[]) for v in views}
            for t, c, dtype, nullable in cols:
                if t in tables:
                    tables[t].columns.append(ColumnInfo(name=c, dtype=dtype, nullable=nullable == "YES"))
            if self._row_counts is not None:
                counts = self._row_counts()
                for v, info in tables.items():
                    info.row_count = counts.get(v)
                return list(tables.values())
            for v, info in tables.items():
                try:
                    info.row_count = self._cur.execute(f"SELECT count(*) FROM {ident(v, True).sql('duckdb')}").fetchall()[0][0]
                except duckdb.Error:  # an input went missing: the view is broken, its rows unknown
                    info.row_count = None
        return list(tables.values())

    @property
    def files(self) -> FileDataSource:
        """The files source whose DuckDB holds the views."""
        return self._files

    def query(self, sql: str, limit: int | None = None) -> pd.DataFrame:
        """Run a guarded, read-only query returning ``limit`` rows (default ``row_limit``, capped at ``max_limit``)."""
        sql = guard_sql(sql, self.dialect, min(limit or self.row_limit, self.max_limit))
        with self._files.lock:
            watchdog = threading.Timer(self.timeout_s, self._cur.interrupt)
            watchdog.start()
            try:
                return self._cur.execute(sql).df()
            except duckdb.InterruptException:
                raise TimeoutError(
                    f"The query timed out after {self.timeout_s}s and was stopped. Aggregate or filter more."
                ) from None
            finally:
                watchdog.cancel()

    def test_connection(self) -> None:
        return None

    def close(self) -> None:
        with self._files.lock:
            try:
                self._cur.close()
            except duckdb.Error:  # the files connection may already be closed
                pass

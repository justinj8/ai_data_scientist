"""Shared sample recipes and a CombineService over the sample: ``retail.db`` (SQLite) plus the uploaded workbook."""

from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from adsci.app.sessions import Session
from adsci.app.store import WorkspaceStore
from adsci.data.databases import ConnectionConfig, SQLAlchemyDataSource

SAMPLE_OUT = Path(__file__).resolve().parents[3] / "sample_data" / "out"
DB = "retail_sqlite"  # the sample database's source name in the app
TARGETS = {"source": "files", "table": "retail_workbook__targets"}
ORDERS_2025_SHEET = {"source": "files", "table": "retail_workbook__orders_2025"}
ORDERS = {"source": DB, "table": "orders"}
CUSTOMERS = {"source": DB, "table": "customers"}


def _year(y: int) -> list[dict]:
    return [{"column": "order_date", "op": "between", "value": [f"{y}-01-01", f"{y}-12-31"]}]


ORDERS_2025_BY_MONTH_REGION = {
    "ref": ORDERS,
    "filter": _year(2025),
    "summarize": {"by": [{"column": "order_date", "bucket": "month"}, {"column": "region"}],
                  "measures": [{"column": "revenue", "agg": "sum"}]},
}

RECIPE_ORDERS_SUMMED_JOIN_TARGETS = {
    "name": "orders + targets", "kind": "join",
    "inputs": [ORDERS_2025_BY_MONTH_REGION, {"ref": TARGETS}],
    "keys": [{"left": "order_date_month", "right": "month"}, {"left": "region", "right": "region"}],
    "keep": "left",
}
RECIPE_ORDERS_JOIN_CUSTOMERS = {
    "name": "orders + customers", "kind": "join",
    "inputs": [{"ref": ORDERS}, {"ref": CUSTOMERS}],
    "keys": [{"left": "customer_id", "right": "customer_id"}],
    "keep": "left",
}
RECIPE_STACK_2025_SHEET_AND_2024_DB = {
    "name": "orders 2024 and 2025", "kind": "stack",
    "inputs": [{"ref": ORDERS_2025_SHEET}, {"ref": ORDERS, "filter": _year(2024)}],
}
RECIPE_TARGETS_WEST_JOIN = {
    "name": "west targets", "kind": "join",
    "inputs": [{"ref": TARGETS, "filter": [{"column": "region", "op": "=", "value": "West"}]},
               ORDERS_2025_BY_MONTH_REGION],
    "keys": [{"left": "month", "right": "order_date_month"}, {"left": "region", "right": "region"}],
    "keep": "left",
}
RECIPE_MANY_TO_MANY_ON_REGION = {
    "name": "orders x customers by region", "kind": "join",
    "inputs": [{"ref": ORDERS}, {"ref": CUSTOMERS}],
    "keys": [{"left": "region", "right": "region"}],
    "keep": "matches",
}


class SampleDb(SQLAlchemyDataSource):
    """The sample SQLite database as a source that counts its queries and can be told to fail."""

    def __init__(self, path: Path, settings, name: str = DB, password: str | None = None) -> None:
        cfg = ConnectionConfig(engine="sqlite", database=str(path), password=SecretStr(password) if password else None)
        super().__init__(name, cfg, settings)
        self.calls = 0
        self.error: str | None = None

    def query(self, sql: str, limit: int | None = None):
        self.calls += 1
        if self.error:
            raise RuntimeError(self.error)
        return super().query(sql, limit)


@pytest.fixture(scope="session")
def truth() -> dict[str, int]:
    """Order counts per year, read from the sample CSV (never hard-coded)."""
    orders = pd.read_csv(SAMPLE_OUT / "orders.csv", usecols=["order_date"])
    years = orders["order_date"].str[:4].value_counts()
    return {"orders_2024_count": int(years["2024"]), "orders_2025_count": int(years["2025"]), "orders": len(orders)}


@pytest.fixture
def ws_store(tmp_path) -> WorkspaceStore:
    st = WorkspaceStore(tmp_path / "adsci.db", Fernet.generate_key())
    st.create("W", wid="W")
    return st


@pytest.fixture
def session(tmp_path, settings):
    """A workspace session with the workbook uploaded and a writable copy of retail.db connected."""
    s = Session(id="W", dir=tmp_path / "ws", settings=settings)
    s.files.add_file(SAMPLE_OUT / "retail_workbook.xlsx")
    db = tmp_path / "retail.db"
    shutil.copy(SAMPLE_OUT / "retail.db", db)
    s.sources[DB] = SampleDb(db, settings)
    yield s
    s.close()


@pytest.fixture
def svc(session, ws_store):
    from adsci.combine.service import CombineService

    return CombineService(session, ws_store)


def sample_workspace(mgr, name: str = "W"):
    """A workspace session built by ``mgr`` with the workbook uploaded and a saved copy of retail.db connected."""
    s = mgr.create(name)
    s.files.add_file(SAMPLE_OUT / "retail_workbook.xlsx")
    db = s.dir / "retail.db"
    shutil.copy(SAMPLE_OUT / "retail.db", db)
    cfg = ConnectionConfig(engine="sqlite", database=str(db))
    mgr.store.put_source(s.id, DB, cfg)
    s.sources[DB] = mgr._open_source(DB, cfg)
    return s

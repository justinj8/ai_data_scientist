import os
import shutil

import pytest
from sqlalchemy import exc as sa_exc
from sqlalchemy import text

from adsci.data.databases import ConnectionConfig, ConnectionFailed, SQLAlchemyDataSource, build_url
from adsci.data.sql_guard import UnsafeSQLError

from .conftest import SAMPLE


@pytest.fixture
def retail_sqlite(tmp_path):
    p = tmp_path / "retail.db"
    shutil.copy(SAMPLE / "retail.db", p)
    return p


def test_sqlite_source_schema_and_query(retail_sqlite, settings):
    src = SQLAlchemyDataSource("shop", ConnectionConfig(engine="sqlite", database=str(retail_sqlite)), settings)
    tables = {t.name: t for t in src.schema()}
    assert {"orders", "customers"} <= set(tables)
    assert tables["orders"].row_count > 70000
    assert "revenue" in [c.name for c in tables["orders"].columns]
    assert len(src.query("select * from orders")) == settings.sql_row_limit
    assert len(src.query("select * from orders", limit=3)) == 3
    with pytest.raises(UnsafeSQLError):
        src.query("delete from orders")
    assert src.dialect == "sqlite" and src.kind == "database"


def test_sqlite_is_read_only_even_if_guard_bypassed(retail_sqlite, settings):
    src = SQLAlchemyDataSource("shop", ConnectionConfig(engine="sqlite", database=str(retail_sqlite)), settings)
    with src.engine.connect() as c, pytest.raises(sa_exc.DBAPIError):
        c.execute(text("delete from orders"))


@pytest.mark.parametrize(
    "cfg,prefix",
    [
        (dict(engine="postgresql", host="h", port=5432, database="d", username="u", password="p"), "postgresql+psycopg"),
        (dict(engine="mysql", host="h", database="d", username="u", password="p"), "mysql+pymysql"),
        (dict(engine="sqlite", database="/tmp/x.db"), "sqlite"),
        (dict(engine="mssql", host="h", database="d", username="u", password="p"), "mssql+pymssql"),
        (dict(engine="snowflake", account="acc", username="u", password="p", database="DB", db_schema="PUBLIC", warehouse="WH"), "snowflake"),
        (dict(engine="bigquery", project="proj", dataset="ds"), "bigquery"),
    ],
)
def test_url_building(cfg, prefix):
    assert build_url(ConnectionConfig(**cfg)).drivername == prefix


def test_raw_url_overrides_fields():
    cfg = ConnectionConfig(engine="postgresql", url="postgresql+psycopg://a:b@host:1/db")
    assert build_url(cfg).host == "host"


def test_secrets_not_in_repr_or_errors(settings):
    cfg = ConnectionConfig(engine="postgresql", host="127.0.0.1", port=1, database="x", username="u", password="hunter2")
    assert "hunter2" not in repr(cfg)
    with pytest.raises(ConnectionFailed) as e:
        SQLAlchemyDataSource("pg", cfg, settings).test_connection()
    assert "hunter2" not in str(e.value)


def test_unknown_engine_rejected():
    with pytest.raises(ValueError):
        ConnectionConfig(engine="oracle")


@pytest.mark.skipif(not os.getenv("ADSCI_TEST_PG_URL"), reason="needs Postgres (ADSCI_TEST_PG_URL)")
def test_postgres_live(settings):
    cfg = ConnectionConfig(engine="postgresql", url=os.environ["ADSCI_TEST_PG_URL"])
    src = SQLAlchemyDataSource("pg", cfg, settings)
    src.test_connection()
    assert {"orders", "customers"} <= {t.name for t in src.schema()}
    assert src.query("select count(*) as n from orders")["n"][0] > 0
    with src.engine.connect() as c, pytest.raises(sa_exc.DBAPIError):
        c.execute(text("create table z(a int)"))


@pytest.mark.parametrize(
    "cfg",
    [
        dict(engine="snowflake", account="acc", username="u", password="p", database="DB", warehouse="WH"),
        dict(engine="mssql", host="h", database="d", username="u", password="p"),
        dict(engine="mysql", host="h", database="d", username="u", password="p"),
    ],
)
def test_engine_creation_is_lazy(cfg, settings):
    # Creating the source must not open a network connection.
    SQLAlchemyDataSource("x", ConnectionConfig(**cfg), settings)


def test_bigquery_without_credentials_fails_cleanly(settings, monkeypatch):
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    with pytest.raises(ConnectionFailed, match="service-account"):
        SQLAlchemyDataSource("bq", ConnectionConfig(engine="bigquery", project="p", dataset="d"), settings)


def test_query_limit_can_exceed_default_up_to_analysis_limit(retail_sqlite, settings):
    settings.analysis_row_limit = 20_000
    src = SQLAlchemyDataSource("shop", ConnectionConfig(engine="sqlite", database=str(retail_sqlite)), settings)
    assert len(src.query("select * from orders", limit=1_000_000)) == 20_000


def test_postgres_ssl_verifies_certificate_and_hostname(settings):
    from adsci.data.databases import build_engine

    cfg = ConnectionConfig(engine="postgresql", host="db.example.com", database="d", username="u", password="p", ssl=True)
    q = build_engine(cfg, settings).url.query
    assert q["sslmode"] == "verify-full" and q["sslrootcert"] == "system"


def test_mysql_ssl_verifies_certificate_and_hostname(settings):
    from adsci.data.databases import _connect_args

    args = _connect_args(ConnectionConfig(engine="mysql", host="h", database="d", username="u", password="p", ssl=True),
                         settings)
    assert args["ssl"]["ca"] and args["ssl_verify_cert"] is True and args["ssl_verify_identity"] is True


def test_schema_reflects_views_and_counts_rows(tmp_path, settings):
    import sqlite3

    p = tmp_path / "v.db"
    with sqlite3.connect(p) as c:
        c.executescript("create table a(x int, y text); insert into a values (1,'p'),(2,'q');"
                        "create view v as select x from a;")
    src = SQLAlchemyDataSource("s", ConnectionConfig(engine="sqlite", database=str(p)), settings)
    tables = {t.name: t for t in src.schema()}
    assert [c.name for c in tables["a"].columns] == ["x", "y"] and tables["a"].row_count == 2
    assert [c.name for c in tables["v"].columns] == ["x"] and tables["v"].row_count == 2


def test_schema_falls_back_to_per_table_columns(retail_sqlite, settings, monkeypatch):
    import sqlalchemy as sa

    def unsupported(self, *a, **k):
        raise NotImplementedError

    monkeypatch.setattr(sa.engine.reflection.Inspector, "get_multi_columns", unsupported)
    src = SQLAlchemyDataSource("shop", ConnectionConfig(engine="sqlite", database=str(retail_sqlite)), settings)
    assert "revenue" in [c.name for c in {t.name: t for t in src.schema()}["orders"].columns]


def test_sqlite_statement_deadline(retail_sqlite, settings):
    settings.sql_timeout_s = 1
    src = SQLAlchemyDataSource("shop", ConnectionConfig(engine="sqlite", database=str(retail_sqlite)), settings)
    slow = "with recursive n(i) as (select 1 union all select i + 1 from n where i < 1000000000) select count(*) from n"
    with pytest.raises(TimeoutError, match="timed out"):
        src.query(slow)
    assert len(src.query("select * from orders", limit=5)) == 5  # the same pooled connection works afterwards


def test_bigquery_engine_has_a_job_timeout(settings):
    import json

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from adsci.data.databases import build_engine

    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    key = {"type": "service_account", "project_id": "p", "private_key_id": "k", "private_key": pem,
           "client_email": "x@p.iam.gserviceaccount.com", "client_id": "1", "token_uri": "https://oauth2.example/token"}
    cfg = ConnectionConfig(engine="bigquery", project="p", dataset="d", credentials_json=json.dumps(key))
    engine = build_engine(cfg, settings)  # lazy: no network
    assert int(engine.get_execution_options()["job_config"].job_timeout_ms) == settings.sql_timeout_s * 1000

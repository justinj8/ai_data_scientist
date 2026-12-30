"""Live, read-only database sources: Postgres, MySQL/MariaDB, SQLite, SQL Server, Snowflake, BigQuery."""

from __future__ import annotations

import json
import threading
import time
from typing import Literal

import pandas as pd
import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy.engine import URL, make_url
from sqlalchemy.engine.reflection import ObjectKind

from adsci.config import Settings
from adsci.data.base import ColumnInfo, TableInfo
from adsci.data.sql_guard import guard_sql

Engine = Literal["postgresql", "mysql", "sqlite", "mssql", "snowflake", "bigquery"]

DIALECTS: dict[str, str] = {
    "postgresql": "postgres",
    "mysql": "mysql",
    "sqlite": "sqlite",
    "mssql": "tsql",
    "snowflake": "snowflake",
    "bigquery": "bigquery",
}
_DRIVERS = {
    "postgresql": "postgresql+psycopg",
    "mysql": "mysql+pymysql",
    "mssql": "mssql+pymssql",
}
_DEFAULT_PORTS = {"postgresql": 5432, "mysql": 3306, "mssql": 1433}
MAX_TABLES = 200


class ConnectionFailed(Exception):
    """A connection could not be opened. The message never contains credentials."""


class ConnectionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    engine: Engine
    host: str | None = None
    port: int | None = None
    database: str | None = None
    username: str | None = None
    password: SecretStr | None = None
    ssl: bool = False
    account: str | None = None  # Snowflake account identifier
    warehouse: str | None = None
    role: str | None = None
    db_schema: str | None = None
    project: str | None = None  # BigQuery
    dataset: str | None = None
    credentials_json: SecretStr | None = None  # BigQuery service-account JSON
    url: SecretStr | None = None  # raw SQLAlchemy URL; overrides the fields above
    hostaddr: str | None = None  # an address checked for ``host``: connect there (the public demo pins it)

    def secrets(self) -> list[str]:
        out = [s.get_secret_value() for s in (self.password, self.credentials_json, self.url) if s]
        if self.url:
            pw = make_url(self.url.get_secret_value()).password
            if pw:
                out.append(str(pw))
        return [s for s in out if s]


def build_url(cfg: ConnectionConfig) -> URL:
    if cfg.url is not None:
        return make_url(cfg.url.get_secret_value())
    password = cfg.password.get_secret_value() if cfg.password else None
    if cfg.engine == "sqlite":
        return make_url(f"sqlite:///file:{cfg.database}?mode=ro&uri=true")
    if cfg.engine == "bigquery":
        return URL.create("bigquery", host=cfg.project, database=cfg.dataset)
    if cfg.engine == "snowflake":
        database = cfg.database if not cfg.db_schema else f"{cfg.database}/{cfg.db_schema}"
        query = {k: v for k, v in {"warehouse": cfg.warehouse, "role": cfg.role}.items() if v}
        return URL.create(
            "snowflake", username=cfg.username, password=password, host=cfg.account, database=database, query=query
        )
    query = {}
    host = cfg.host
    if cfg.hostaddr:
        if cfg.engine == "postgresql":
            query["hostaddr"] = cfg.hostaddr  # libpq connects here and still checks TLS against ``host``
        elif not cfg.ssl:
            host = cfg.hostaddr  # with TLS, MySQL verifies the name, so it keeps it (the firewall backstops)
    if cfg.ssl and cfg.engine == "postgresql":
        # Encrypt AND verify the server certificate and hostname against the system CA store (libpq >= 16).
        query["sslmode"] = "verify-full"
        query["sslrootcert"] = "system"
    return URL.create(
        _DRIVERS[cfg.engine],
        username=cfg.username,
        password=password,
        host=host,
        port=cfg.port or _DEFAULT_PORTS.get(cfg.engine),
        database=cfg.database,
        query=query,
    )


def _connect_args(cfg: ConnectionConfig, settings: Settings) -> dict:
    timeout_s = settings.sql_timeout_s
    if cfg.engine == "postgresql":
        return {
            "options": f"-c default_transaction_read_only=on -c statement_timeout={timeout_s * 1000}",
            "connect_timeout": 10,
        }
    if cfg.engine == "mysql":
        args: dict = {"connect_timeout": 10, "read_timeout": timeout_s + 5}
        if cfg.ssl:
            import certifi

            # Verify the certificate chain and the hostname, not just encrypt.
            args.update(ssl={"ca": certifi.where()}, ssl_verify_cert=True, ssl_verify_identity=True)
        return args
    if cfg.engine == "mssql":
        return {"timeout": timeout_s, "login_timeout": 10}
    if cfg.engine == "snowflake":
        return {"session_parameters": {"STATEMENT_TIMEOUT_IN_SECONDS": timeout_s}}
    if cfg.engine == "sqlite":
        return {"check_same_thread": False}
    return {}


def build_engine(cfg: ConnectionConfig, settings: Settings) -> sa.Engine:
    """Create an engine whose sessions are read-only and time-limited where the database supports it."""
    url = build_url(cfg)
    timeout_s = settings.sql_timeout_s
    backend = url.get_backend_name()
    kwargs: dict = {"pool_pre_ping": True}
    args = _connect_args(cfg, settings) if cfg.url is None or backend == cfg.engine else {}
    if args:
        kwargs["connect_args"] = args
    if backend == "bigquery":
        url = url.update_query_dict({"maximum_bytes_billed": str(settings.bigquery_max_bytes_billed)})
        if cfg.credentials_json:
            kwargs["credentials_info"] = json.loads(cfg.credentials_json.get_secret_value())

    engine = sa.create_engine(url, **kwargs)

    if backend == "sqlite":
        _sqlite_deadline(engine, timeout_s)
    if backend == "bigquery":
        from google.cloud.bigquery import QueryJobConfig

        # Merged into the client's default job config (which keeps maximum_bytes_billed and the dataset).
        engine.update_execution_options(job_config=QueryJobConfig(job_timeout_ms=timeout_s * 1000))

    if backend == "mysql":

        @sa.event.listens_for(engine, "connect")
        def _mysql_session(dbapi_conn, _record):  # pragma: no cover - needs a live MySQL
            cur = dbapi_conn.cursor()
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            cur.execute(f"SET SESSION MAX_EXECUTION_TIME = {timeout_s * 1000}")
            cur.close()

    return engine


_SQLITE_CHECK_EVERY = 10_000  # VM instructions between deadline checks


def _sqlite_deadline(engine: sa.Engine, timeout_s: int) -> None:
    """SQLite has no statement timeout: abort a statement (and the fetching of its rows) after ``timeout_s``."""

    @sa.event.listens_for(engine, "connect")
    def _install(dbapi_conn, record):
        deadline = record.info["adsci_deadline"] = [None]

        def check() -> int:
            return int(deadline[0] is not None and time.monotonic() > deadline[0])

        dbapi_conn.set_progress_handler(check, _SQLITE_CHECK_EVERY)

    @sa.event.listens_for(engine, "checkout")
    def _idle(_dbapi_conn, record, _proxy):
        record.info.get("adsci_deadline", [None])[0] = None  # the pool's pre-ping runs outside any statement

    @sa.event.listens_for(engine, "before_cursor_execute")
    def _start(conn, _cursor, _statement, _params, _context, _executemany):
        slot = conn.connection.info.get("adsci_deadline")
        if slot is not None:
            slot[0] = time.monotonic() + timeout_s


def _scrub(message: str, secrets: list[str]) -> str:
    for s in secrets:
        message = message.replace(s, "***")
    return message


class SQLAlchemyDataSource:
    kind: Literal["database"] = "database"

    def __init__(self, name: str, cfg: ConnectionConfig, settings: Settings) -> None:
        self.name = name
        self.cfg = cfg
        self.settings = settings
        self.dialect = DIALECTS[cfg.engine]
        try:
            self.engine = build_engine(cfg, settings)
        except Exception as e:  # noqa: BLE001 - driver-specific (e.g. missing Google credentials)
            hint = (
                " Provide a service-account JSON key for BigQuery."
                if cfg.engine == "bigquery"
                else ""
            )
            first = str(e).splitlines()[0] if str(e) else type(e).__name__
            raise ConnectionFailed(_scrub(f"Could not set up {cfg.engine}: {first}.{hint}", cfg.secrets())) from None
        self._schema_cache: list[TableInfo] | None = None
        self._lock = threading.Lock()

    def scrub(self, message: str) -> str:
        """``message`` with this connection's secrets (passwords, keys, URL) masked, safe to show or store."""
        return _scrub(message, self.cfg.secrets())

    def test_connection(self) -> None:
        try:
            with self.engine.connect() as c:
                c.execute(sa.text("SELECT 1"))
        except Exception as e:  # noqa: BLE001 - every driver raises its own types
            first = str(e).splitlines()[0] if str(e) else type(e).__name__
            raise ConnectionFailed(_scrub(f"Could not connect to {self.cfg.engine}: {first}", self.cfg.secrets())) from None

    def schema(self, refresh: bool = False) -> list[TableInfo]:
        with self._lock:
            if self._schema_cache is not None and not refresh:
                return self._schema_cache
            insp = sa.inspect(self.engine)
            schema = self.cfg.db_schema if self.cfg.engine != "snowflake" else None
            names = list(insp.get_table_names(schema=schema))
            try:
                names += list(insp.get_view_names(schema=schema))
            except NotImplementedError:  # pragma: no cover
                pass
            names = sorted(set(names))[:MAX_TABLES]
            columns = self._columns(insp, names, schema)
            counts = self._row_counts(names, schema)
            tables = [
                TableInfo(name=f"{schema}.{t}" if schema else t, columns=columns[t], row_count=counts.get(t))
                for t in names
            ]
            self._schema_cache = tables
            return tables

    @staticmethod
    def _columns(insp, names: list[str], schema: str | None) -> dict[str, list[ColumnInfo]]:
        """Every table's columns, in one round trip where the dialect can reflect many tables at once."""

        def info(cols: list[dict]) -> list[ColumnInfo]:
            return [ColumnInfo(name=c["name"], dtype=str(c["type"]), nullable=bool(c.get("nullable", True)))
                    for c in cols]

        multi: dict = {}
        try:
            multi = insp.get_multi_columns(schema=schema, filter_names=names, kind=ObjectKind.ANY)
        except (NotImplementedError, AttributeError):
            pass
        by_name = {key[1]: cols for key, cols in multi.items()}
        return {t: info(by_name[t]) if t in by_name else info(insp.get_columns(t, schema=schema)) for t in names}

    def _row_counts(self, names: list[str], schema: str | None) -> dict[str, int]:
        """Row counts where they are cheap: exact for SQLite, the planner's estimate for Postgres (one query)."""
        out: dict[str, int] = {}
        try:
            with self.engine.connect() as c:
                if self.cfg.engine == "sqlite":
                    for t in names:
                        qualified = f"{schema}.{t}" if schema else t
                        try:
                            out[t] = int(c.execute(sa.text(f'SELECT count(*) FROM "{qualified}"')).scalar_one())
                        except sa.exc.DBAPIError:  # one unreadable table (or a timeout) leaves its count unknown
                            c.rollback()
                elif self.cfg.engine == "postgresql":
                    rows = c.execute(
                        sa.text(
                            "SELECT c.relname, c.reltuples::bigint FROM pg_class c "
                            "JOIN pg_namespace n ON n.oid = c.relnamespace "
                            "WHERE n.nspname = coalesce(:s, current_schema()) AND c.relname = ANY(:names)"
                        ),
                        {"s": schema, "names": names},
                    ).all()
                    out = {t: int(v) for t, v in rows if v is not None and v >= 0}
        except Exception:  # noqa: BLE001 - row counts are best-effort
            return out
        return out

    def query(self, sql: str, limit: int | None = None) -> pd.DataFrame:
        """Run a guarded, read-only query returning ``limit`` rows (default ``sql_row_limit``,
        capped at ``analysis_row_limit``)."""
        n = min(limit or self.settings.sql_row_limit, self.settings.analysis_row_limit)
        safe = guard_sql(sql, self.dialect, n)
        try:
            with self.engine.connect() as c:
                return pd.read_sql(sa.text(safe), c)
        except (sa.exc.OperationalError, pd.errors.DatabaseError) as e:  # pandas wraps the driver's error
            if self.cfg.engine == "sqlite" and "(sqlite3.OperationalError) interrupted" in str(e):
                raise TimeoutError(
                    f"The query timed out after {self.settings.sql_timeout_s}s and was stopped. Aggregate or "
                    "filter more."
                ) from None
            raise

    def close(self) -> None:
        self.engine.dispose()

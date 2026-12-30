"""Snapshots: copies of database inputs (after their pushed-down filter and summary) in the workspace DuckDB.

A preview pulls into a temporary table, kept in a small per-workspace cache. Saving promotes the cached copy to
``snap."<key>"`` without pulling again. Saved snapshots survive restarts; their metadata lives in the store.
DuckDB can't reach the database (external access is off), so every pull goes through the source's own guarded
``query`` and the rows are written from a DataFrame.

Locking: one lock per snapshot key, held across that key's pull, so the same input is never pulled twice at once.
A short ``_state`` lock guards the preview cache and is never held during a pull, so one slow database never
holds up previews of other inputs, or lookups of copies that are already cached.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import Counter, OrderedDict
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pandas as pd
from pydantic import BaseModel
from sqlglot import exp

from adsci.combine.recipe import Input, TableRef, output_types
from adsci.combine.sql import pull_sql
from adsci.data.base import DataSource
from adsci.data.files import FRAME, FileDataSource

if TYPE_CHECKING:
    from adsci.app.store import WorkspaceStore

SNAP_SCHEMA = "snap"
TEMP_CATALOG = "temp"
PREVIEW_CACHE = 8
DEFAULT_CAP = 200_000
_ERROR_CHARS = 300

_NUMBER_TYPE = re.compile(
    r"^(TINY|SMALL|MEDIUM|BIG|HUGE)?INT(EGER)?\d*\b|^(U?INT\d+|REAL|FLOAT\d*|DOUBLE|NUMERIC|DECIMAL|NUMBER|MONEY"
    r"|SMALLMONEY)\b"
)


class SnapshotError(Exception):
    """A database input could not be pulled. The message is scrubbed of the source's secrets."""


class SnapshotInfo(BaseModel):
    key: str
    source: str
    table: str
    taken_at: datetime
    rows: int
    truncated: bool
    total_rows: int | None  # None when truncated: the pull stops at the cap, so the full count is unknown
    error: str | None = None  # set only on a failed refresh; never stored


def snapshot_key(source: str, inp: Input) -> str:
    """``<source>__<table>__<hash12>``; the hash covers source, table, filter and summary, so equal names that
    split differently (``a__b`` + ``c`` vs ``a`` + ``b__c``) never collide."""
    if not isinstance(inp.ref, TableRef):
        raise ValueError("Only database tables are snapshotted.")
    spec = {"source": source, "table": inp.ref.table, **inp.model_dump(mode="json", include={"filter", "summarize"})}
    canonical = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return f"{source}__{inp.ref.table}__{hashlib.sha256(canonical.encode()).hexdigest()[:12]}"


def dtype_kind(dtype: str) -> str:
    """A database column type as one of the recipe's ``number|text|date|bool``."""
    d = dtype.strip().upper()
    if d.startswith("BOOL") or d == "BIT":
        return "bool"
    if d.startswith(("DATE", "TIME")):  # DATE, DATETIME, DATETIME2, TIME, TIMESTAMP...
        return "date"
    if _NUMBER_TYPE.match(d):
        return "number"
    return "text"


def schema_col_types(src: DataSource, table: str) -> dict[str, str] | None:
    """Column -> recipe type for ``table`` from the source's (cached) schema; None when it isn't listed."""
    for t in src.schema():
        if t.name == table:
            return {c.name: dtype_kind(c.dtype) for c in t.columns}
    return None


def coerce_frame(df: pd.DataFrame, types: dict[str, str]) -> pd.DataFrame:
    """Store pulled columns as the type the catalog reports for them: ISO text the catalog reads as dates becomes
    dates (SQLite keeps dates as TEXT), and number-typed object columns (decimals) become numbers. A column is
    left as it is when converting would lose a value."""
    out = df
    for col, kind in types.items():
        if col not in df.columns:
            continue
        s = df[col]
        if kind == "date" and not pd.api.types.is_datetime64_any_dtype(s):
            converted = _to_datetime(s)
        elif kind == "number" and s.dtype == object:
            converted = pd.to_numeric(s, errors="coerce")
        else:
            continue
        if converted is not None and int(converted.notna().sum()) == int(s.notna().sum()):
            if out is df:
                out = df.copy()
            out[col] = converted
    return out


def _to_datetime(s: pd.Series) -> pd.Series | None:
    for fmt in ("ISO8601", None):
        try:
            return pd.to_datetime(s, errors="coerce", format=fmt)
        except (TypeError, ValueError):  # mixed time zones, or values pandas can't hold
            continue
    return None


def describe_error(src: DataSource, e: Exception) -> str:
    """A one-line error safe to show: scrubbed by the source itself, or only the error's type if it can't."""
    scrub = getattr(src, "scrub", None)
    if scrub is None:
        return type(e).__name__
    lines = str(e).strip().splitlines()
    return scrub(lines[0] if lines else type(e).__name__)[:_ERROR_CHARS]


def _ident(key: str) -> exp.Identifier:
    return exp.to_identifier(key, quoted=True)


class SnapshotManager:
    def __init__(self, files: FileDataSource, store: WorkspaceStore, wid: str, cap: int = DEFAULT_CAP) -> None:
        self.files = files
        self.store = store
        self.wid = wid
        self.cap = cap
        self._previews: OrderedDict[str, SnapshotInfo] = OrderedDict()  # temp tables, oldest first
        self._state = threading.Lock()  # guards _previews, _pins and _keys; held briefly, never during a pull
        self._keys: dict[str, threading.Lock] = {}  # key -> its lock: one pull per key at a time
        self._pins: Counter[str] = Counter()  # preview copies in use by a preview or save: never evicted

    def _key_lock(self, key: str) -> threading.Lock:
        with self._state:
            return self._keys.setdefault(key, threading.Lock())

    @contextmanager
    def pinned(self, keys: Iterable[str]) -> Iterator[None]:
        """Keep the preview copies of ``keys`` cached while the caller reads them, even past ``PREVIEW_CACHE``
        (a preview pulled by someone else meanwhile would otherwise evict them)."""
        keys = list(keys)
        with self._state:
            self._pins.update(keys)
        try:
            yield
        finally:
            with self._state:
                self._pins.subtract(keys)
                self._pins += Counter()  # drop the zeros

    # -- lookup -----------------------------------------------------------------------------------------------

    def _saved_keys(self) -> set[str]:
        rows = self.files.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_catalog = current_database() AND table_schema = ?", [SNAP_SCHEMA]
        )
        return {r[0] for r in rows}

    def _saved(self, key: str) -> SnapshotInfo | None:
        meta = self.store.snapshots(self.wid).get(key)
        if meta is None or key not in self._saved_keys():
            return None
        return SnapshotInfo.model_validate(meta)

    def info(self, key: str) -> SnapshotInfo | None:
        saved = self._saved(key)
        if saved is not None:
            return saved
        with self._state:
            return self._previews.get(key)

    def table(self, key: str) -> exp.Table:
        """Where the snapshot's rows are: ``snap."<key>"`` once saved, else the preview's ``temp."<key>"``."""
        if self._saved(key) is not None:
            return exp.Table(this=_ident(key), db=exp.to_identifier(SNAP_SCHEMA))
        with self._state:
            cached = key in self._previews
        if cached:
            return exp.Table(this=_ident(key), db=exp.to_identifier(TEMP_CATALOG))
        raise KeyError(key)

    # -- pulling and writing ----------------------------------------------------------------------------------

    def _pull(self, src: DataSource, inp: Input, col_types: dict[str, str] | None) -> tuple[pd.DataFrame, bool]:
        table = inp.ref.table  # type: ignore[union-attr] - snapshot_key already refused dataset refs
        types = col_types if col_types is not None else schema_col_types(src, table)
        df = src.query(pull_sql(table, inp, src.dialect, self.cap, col_types=types), limit=self.cap + 1)
        truncated = len(df) > self.cap
        if truncated:
            df = df.head(self.cap)
        return (coerce_frame(df, output_types(inp, types)) if types else df), truncated

    def _info(self, key: str, source: str, inp: Input, df: pd.DataFrame, truncated: bool) -> SnapshotInfo:
        return SnapshotInfo(key=key, source=source, table=inp.ref.table, taken_at=datetime.now(UTC),  # type: ignore[union-attr]
                            rows=len(df), truncated=truncated, total_rows=None if truncated else len(df))

    def _write(self, key: str, df: pd.DataFrame, *, temp: bool) -> None:
        if temp:
            self.files.execute(f"CREATE OR REPLACE TEMP TABLE {_ident(key).sql('duckdb')} AS SELECT * FROM {FRAME}",
                               frame=df)
        else:
            target = exp.Table(this=_ident(key), db=exp.to_identifier(SNAP_SCHEMA)).sql("duckdb")
            self.files.execute(f"CREATE OR REPLACE TABLE {target} AS SELECT * FROM {FRAME}", frame=df)

    def _persist(self, info: SnapshotInfo, inp: Input) -> None:
        meta = info.model_dump(mode="json", exclude={"error", "taken_at"}) | {"input": inp.model_dump(mode="json")}
        self.store.put_snapshot(self.wid, info.key, meta, info.taken_at)

    def _cache(self, info: SnapshotInfo) -> None:
        """Cache a preview copy (the caller holds its key lock), evicting the oldest ones past ``PREVIEW_CACHE``.
        A copy that is pinned, or whose key is being pulled or promoted right now, is skipped this time."""
        evicted: list[tuple[str, threading.Lock]] = []
        with self._state:
            self._previews[info.key] = info
            self._previews.move_to_end(info.key)
            extra = len(self._previews) - PREVIEW_CACHE
            for old in list(self._previews):
                if extra <= 0:
                    break
                if old == info.key or self._pins[old]:
                    continue
                lock = self._keys.setdefault(old, threading.Lock())
                if not lock.acquire(blocking=False):  # never wait for another key while holding _state
                    continue
                del self._previews[old]
                evicted.append((old, lock))
                extra -= 1
        for old, lock in evicted:
            try:
                self._drop_temp(old)
            finally:
                lock.release()

    def _drop_temp(self, key: str) -> None:
        self.files.execute(f"DROP TABLE IF EXISTS {TEMP_CATALOG}.{_ident(key).sql('duckdb')}")

    def _promote(self, key: str, inp: Input) -> SnapshotInfo:
        with self._state:
            info = self._previews.pop(key)
        name = _ident(key).sql("duckdb")
        with self.files.lock:
            self.files.execute(f"CREATE OR REPLACE TABLE {SNAP_SCHEMA}.{name} AS SELECT * FROM {TEMP_CATALOG}.{name}")
            self._drop_temp(key)
        self._persist(info, inp)
        return info

    # -- public -----------------------------------------------------------------------------------------------

    def ensure(self, source_name: str, src: DataSource, inp: Input, *, preview: bool,
               col_types: dict[str, str] | None = None) -> SnapshotInfo:
        """The snapshot for ``inp``, pulling it only if no saved or cached copy exists. A preview stays in the
        temporary cache; otherwise the snapshot is saved (promoting a cached preview without a second pull).

        ``col_types`` (column -> recipe type) binds filter values; by default it comes from the source's schema.
        Raises SnapshotError, scrubbed, when the pull fails.
        """
        key = snapshot_key(source_name, inp)
        with self._key_lock(key):  # a second ask for the same input waits for this pull and then reuses it
            saved = self._saved(key)
            if saved is not None:
                return saved
            with self._state:
                cached = self._previews.get(key)
                if cached is not None and preview:
                    self._previews.move_to_end(key)
                    return cached
            if cached is not None:
                return self._promote(key, inp)
            try:
                df, truncated = self._pull(src, inp, col_types)
            except Exception as e:  # noqa: BLE001 - every driver raises its own types
                raise SnapshotError(describe_error(src, e)) from None
            info = self._info(key, source_name, inp, df, truncated)
            self._write(key, df, temp=preview)
            if preview:
                self._cache(info)
            else:
                self._persist(info, inp)
            return info

    def pull(self, src: DataSource, inp: Input, col_types: dict[str, str] | None = None,
             ) -> tuple[pd.DataFrame, bool]:
        """Pull ``inp``'s rows without storing them: (rows, truncated). For ``refresh(pulled=...)``, so a slow pull
        can happen before the caller takes its locks. Raises SnapshotError, scrubbed."""
        try:
            return self._pull(src, inp, col_types)
        except Exception as e:  # noqa: BLE001 - every driver raises its own types
            raise SnapshotError(describe_error(src, e)) from None

    def refresh(self, key: str, src: DataSource, inp: Input, *, col_types: dict[str, str] | None = None,
                pulled: tuple[pd.DataFrame, bool] | SnapshotError | None = None) -> SnapshotInfo:
        """Pull ``key`` again and replace its rows; views that read it see the new rows. On failure the old rows
        stay and the old info comes back with a scrubbed ``error``. ``pulled`` is the result of an earlier
        ``pull`` of the same input (rows, or the error it raised), used instead of pulling here."""
        with self._key_lock(key):
            saved = self._saved(key)
            with self._state:
                cached = self._previews.get(key)
            old = saved or cached
            source = old.source if old else src.name
            if snapshot_key(source, inp) != key:
                raise ValueError("This snapshot was taken from a different input.")
            try:
                if isinstance(pulled, SnapshotError):
                    raise pulled
                df, truncated = pulled if pulled is not None else self.pull(src, inp, col_types)
            except SnapshotError as e:
                if old is None:
                    raise SnapshotError(str(e)) from None
                return old.model_copy(update={"error": str(e)})
            info = self._info(key, source, inp, df, truncated)
            preview_only = saved is None and cached is not None
            self._write(key, df, temp=preview_only)
            if preview_only:
                self._cache(info)
            else:
                self._persist(info, inp)
            return info

    def gc(self, referenced: set[str]) -> None:
        """Drop saved snapshots (tables and metadata) that no dataset uses. Preview copies are left alone. Saves,
        which are the only writers of saved snapshots, hold the workspace lock, as does every caller of this."""
        with self.files.lock:
            for key in self._saved_keys() - referenced:
                self.files.execute(f"DROP TABLE IF EXISTS {SNAP_SCHEMA}.{_ident(key).sql('duckdb')}")
            for key in set(self.store.snapshots(self.wid)) - referenced:
                self.store.delete_snapshot(self.wid, key)

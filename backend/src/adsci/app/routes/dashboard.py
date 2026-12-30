"""The Dashboard tab's one endpoint: an automatic, cross-filtering overview of a table or combined dataset."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import OrderedDict

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlglot import exp

from adsci.app.public.visitor import owned_workspace
from adsci.briefing.runner import LOAD_ROWS, dataset_inputs, dataset_state, pick_tables, scan_tables
from adsci.combine.source import COMBINED_SOURCE
from adsci.dashboard.builder import DashboardError, DashboardQuery, Prepared, build, prepare
from adsci.data.files import coerce_date_columns
from adsci.data.identifiers import select_all_sql, table_expr
from adsci.data.sql_guard import random_sample_sql

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

CACHE_SIZE = 4
CACHE_TTL_S = 300.0


class FrameCache:
    """The last few prepared tables. A table is keyed by its row count and upload time (and, for a combined
    dataset, the datasets' recipes and snapshot times), so an upload or a refresh reads it again; the TTL covers
    database edits a row count can't see, and ``reload`` skips the cache."""

    def __init__(self, size: int = CACHE_SIZE, ttl: float = CACHE_TTL_S) -> None:
        self._items: OrderedDict[str, tuple[float, Prepared]] = OrderedDict()
        self._lock = threading.Lock()
        self._size, self._ttl = size, ttl

    def get(self, key: str) -> Prepared | None:
        with self._lock:
            hit = self._items.get(key)
            if hit is None or time.monotonic() - hit[0] > self._ttl:
                self._items.pop(key, None)
                return None
            self._items.move_to_end(key)
            return hit[1]

    def put(self, key: str, value: Prepared) -> None:
        with self._lock:
            self._items[key] = (time.monotonic(), value)
            self._items.move_to_end(key)
            while len(self._items) > self._size:
                self._items.popitem(last=False)


def _cache(request: Request) -> FrameCache:
    cache = getattr(request.app.state, "dashboard_frames", None)
    if cache is None:
        cache = request.app.state.dashboard_frames = FrameCache()
    return cache


def _readable(e: BaseException) -> str:
    return (str(e).strip().splitlines() or [type(e).__name__])[0][:300]


def _load(request: Request, wid: str, q: DashboardQuery) -> dict:
    session = request.app.state.sessions.get(wid)
    tables, stamps = scan_tables(session)
    if q.source is None or q.table is None:
        picked = pick_tables(tables, dataset_inputs(session))
        if not picked:
            return {"source": None, "table": None, "empty": True}
        source, table = picked[0][0], picked[0][1]
    else:
        source, table = q.source, q.table
    src = session.sources.get(source)
    if src is None:
        raise HTTPException(status_code=404, detail=f"No source '{source}' in this workspace.")
    row_count = next((r for s, t, r in tables if s == source and t == table), -1)
    if row_count == -1 and table not in {t.name for t in src.schema()}:
        raise HTTPException(status_code=404, detail=f"No table '{table}' in source '{source}'.")
    state = dataset_state(session) if source == COMBINED_SOURCE else None
    key = json.dumps([wid, source, table, row_count, stamps.get((source, table)), state], default=str)
    cache = _cache(request)
    prepared = None if q.reload else cache.get(key)
    if prepared is None:
        try:
            df = _read(src, table, row_count)
        except Exception as e:  # noqa: BLE001 - the source's own error, shown as a reason
            log.info("dashboard: %s.%s unreadable: %s", source, table, e)
            raise HTTPException(status_code=409, detail=f"Couldn't read {table}: {_readable(e)}") from None
        if src.kind != "file":  # uploaded files already have typed dates
            coerce_date_columns(df)
        prepared = prepare(df)
        cache.put(key, prepared)
    try:
        out = build(prepared, q)
    except DashboardError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    sampled = len(prepared.df) >= LOAD_ROWS or (row_count is not None and row_count > len(prepared.df))
    return {"source": source, "table": table, "empty": False, "table_rows": row_count, "sampled": sampled, **out}


def _read(src, table: str, row_count: int | None):
    """Up to ``LOAD_ROWS`` rows of ``table``: a random sample of them when the table is larger, so the overview
    spans all of it rather than its first rows; the first rows when the engine can't sample."""
    quote_all = src.kind in ("file", "combined")
    if row_count is not None and row_count > LOAD_ROWS:
        whole = exp.select("*").from_(table_expr(table, quote_all)).sql(dialect=src.dialect)
        try:
            return src.query(random_sample_sql(whole, src.dialect, LOAD_ROWS), limit=LOAD_ROWS)
        except Exception as e:  # noqa: BLE001 - an engine without a usable random function
            log.info("dashboard: random sample of %s failed, reading the first rows: %s", table, e)
    return src.query(select_all_sql(table, src.dialect, LOAD_ROWS, quote_all=quote_all), limit=LOAD_ROWS)


@router.post("/workspaces/{wid}/dashboard", dependencies=[Depends(owned_workspace)])
async def dashboard(request: Request, wid: str, q: DashboardQuery) -> dict:
    return await asyncio.to_thread(_load, request, wid, q)

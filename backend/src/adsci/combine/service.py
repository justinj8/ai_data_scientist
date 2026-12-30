"""CombineService: saved combined datasets of one workspace, as DuckDB views over files, snapshots and other views.

Order of a save: validate, guard against row explosions, promote every database input's preview copy to a saved
snapshot, ``CREATE OR REPLACE VIEW``, persist, then drop the snapshots no dataset reads any more. One lock per
workspace (this service: one per session) serializes saves, deletes, refreshes, restores and that cleanup, so the
cleanup's set of referenced snapshots is always computed after the last save finished.

Database pulls are the slow part, so a preview or save first pulls its inputs' preview copies *outside* the
workspace lock (``_prefetch``); under the lock it then only reads copies that are already there. A slow database
never holds up other previews, the dataset list or a save that doesn't read it.

A preview never creates a view. It reads the database inputs' temporary copies through the files source's own
connection (``files.fetch_df``): temporary tables belong to that connection, so the ``combined`` cursor can't see them.
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

import duckdb
import pandas as pd
from pydantic import BaseModel
from sqlglot import exp

from adsci.analytics.profile import semantic_type
from adsci.combine.recipe import (
    _ISO_DATE,
    Condition,
    DatasetRef,
    Input,
    Recipe,
    Ref,
    TableRef,
    _measure_name,
    columns_read,
    dataset_slug,
    output_types,
    validate_recipe,
)
from adsci.combine.snapshots import (
    DEFAULT_CAP,
    SnapshotError,
    SnapshotInfo,
    SnapshotManager,
    coerce_frame,
    describe_error,
    dtype_kind,
    snapshot_key,
)
from adsci.combine.source import COMBINED_SOURCE, CombinedDataSource
from adsci.combine.sql import VIEW_SCHEMA, combine_select, input_select, key_expr, stack_conflicts
from adsci.data.files import FileDataSource
from adsci.data.identifiers import select_all_sql, table_expr

if TYPE_CHECKING:
    from adsci.app.sessions import Session
    from adsci.app.store import WorkspaceStore

log = logging.getLogger(__name__)

EXPLOSION_LIMIT = 2_000_000
PREVIEW_ROWS = 50
TYPE_SAMPLE_ROWS = 500  # rows read to tell ISO date text from other text in a database's TEXT columns
DELETED_DATASET = "a deleted combined dataset"
_ERROR_CHARS = 300
REFRESH_WORKERS = 4  # database pulls a refresh runs side by side
SAMPLE_ROWS = 5000  # rows per table read for match suggestions (ruling R11: row samples, not distinct values)
_AGG_WORDS = {"sum": "summed", "mean": "averaged", "count": "counted"}
_SHOWN_VALUES = 5

DatasetStatus = Literal["ok", "partial", "broken"]


class MatchStats(BaseModel):
    """How a join's keys meet: rows on each side with a partner, and ``max_fanout``, the most right rows one left
    row meets (so each left row appears at most that many times). All zeros for a stack."""

    left_matched: int = 0
    left_total: int = 0
    right_matched: int = 0
    right_total: int = 0
    max_fanout: int = 0


class PreviewOut(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    match: MatchStats | None
    warnings: list[str]
    estimated_rows: int
    # Editing a saved dataset: the output columns the edit removes and adds, and the datasets it would break (they
    # name a removed column). Saving such an edit needs ``confirm_breaking``.
    removed_columns: list[str] = []
    added_columns: list[str] = []
    breaks: list[str] = []


class DatasetOut(BaseModel):
    id: str
    name: str
    slug: str  # its view: ``combined."<slug>"`` (the table name in the ``combined`` source)
    recipe: Recipe
    status: DatasetStatus
    problem: str | None = None
    rows: int | None
    snapshots: list[SnapshotInfo]
    updated_at: datetime


class RecipeError(ValueError):
    """A recipe that can't be saved or previewed; ``messages`` are shown to the user as they are."""

    def __init__(self, messages: list[str]) -> None:
        super().__init__(" ".join(messages))
        self.messages = messages


class BreakingEdit(Exception):
    """An edit that removes columns other datasets read; saving it needs ``confirm_breaking``."""

    def __init__(self, names: list[str], columns: list[str]) -> None:
        self.names = names  # the datasets that would break, by name
        self.columns = columns  # the output columns the edit removes
        super().__init__(breaking_message(names, columns))


def breaking_message(names: list[str], columns: list[str]) -> str:
    quoted = _and([f'"{n}"' for n in names])
    cols = _and(columns)
    verb = "reads" if len(names) == 1 else "read"
    return f"{quoted} {verb} {cols}, which this edit removes. Save anyway to leave {'it' if len(names) == 1 else 'them'} Broken."


def explosion_message(n: int, both: bool = True) -> str:
    """The guard's text; ``both`` when keys repeat on both sides (the usual cause)."""
    if both:
        return f"This would create about {n:,} rows because keys repeat on both sides. Summarize one side first."
    return f"This would create about {n:,} rows. Filter or summarize first."


def _combine_error(e: duckdb.Error) -> RecipeError:
    """A DuckDB failure while combining, as a message: its first line only (later lines quote the SQL)."""
    return RecipeError([f"Couldn't combine these tables: {_first_line(e)}"])


def _first_line(e: BaseException) -> str:
    lines = str(e).strip().splitlines()
    return (lines[0] if lines else type(e).__name__)[:_ERROR_CHARS]


def _and(items: list[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _value(v: Any) -> str:
    return str(v).lower() if isinstance(v, bool) else str(v)


def _condition_text(c: Condition) -> str:
    v = c.value
    if c.op == "between" and isinstance(v, list) and len(v) == 2:
        return f"{c.column} between {_value(v[0])} and {_value(v[1])}"
    if c.op == "in" and isinstance(v, list):
        shown = ", ".join(_value(x) for x in v[:_SHOWN_VALUES])
        more = f" and {len(v) - _SHOWN_VALUES} more" if len(v) > _SHOWN_VALUES else ""
        return f"{c.column} in ({shown}{more})"
    if c.op == "is_empty":
        return f"{c.column} is empty"
    if c.op == "not_empty":
        return f"{c.column} is not empty"
    return f"{c.column} {c.op} {_value(v)}"


def _input_text(inp: Input, label: str) -> str:
    text = label
    if inp.filter:
        text += " where " + " and ".join(_condition_text(c) for c in inp.filter)
    s = inp.summarize
    if s is not None:
        aggs = {m.agg for m in s.measures}
        verb = _AGG_WORDS.get(aggs.pop(), "summarized") if len(aggs) == 1 else "summarized"
        by = [k.bucket or k.column for k in s.by]
        text += f", {verb} per {_and(by)}" if by else f", {verb}"
    return text


def recipe_summary(recipe: Recipe, label: Callable[[Ref], str]) -> str:
    """One line saying what a recipe does, for the agent: "orders where ..., summed per month and region, joined
    to targets on order_date_month = month and region (all orders kept)"."""
    names = [label(i.ref) for i in recipe.inputs]
    parts = [_input_text(i, n) for i, n in zip(recipe.inputs, names, strict=True)]
    if recipe.kind == "stack":
        return f"{parts[0]} stacked with {_and(parts[1:])}"
    keys = _and([p.left if p.left == p.right else f"{p.left} = {p.right}" for p in recipe.keys])
    keep = {"matches": "only matching rows", "left": f"all {names[0]} kept", "all": "all rows of both kept"}[recipe.keep]
    case = ", ignoring case and spaces" if recipe.normalize else ""
    return f"{parts[0]}, joined to {parts[1]} on {keys} ({keep}{case})"


def _stamp(t: datetime) -> str:
    return (t.astimezone(UTC) if t.tzinfo else t).strftime("%Y-%m-%d %H:%M UTC")


def _quoted(name: str) -> exp.Identifier:
    return exp.to_identifier(name, quoted=True)


def _view(slug: str) -> exp.Table:
    return exp.Table(this=_quoted(slug), db=exp.to_identifier(VIEW_SCHEMA))


def _rel(expr: exp.Expression, alias: str) -> exp.Expression:
    """``expr`` usable in FROM under ``alias``: a table gets the alias, a SELECT becomes an aliased subquery."""
    if isinstance(expr, exp.Table):
        t = expr.copy()
        t.set("alias", exp.TableAlias(this=exp.to_identifier(alias)))
        return t
    return exp.Subquery(this=expr.copy(), alias=exp.TableAlias(this=exp.to_identifier(alias)))


def _table_inputs(datasets: dict[str, _Dataset], d: _Dataset) -> list[tuple[_Dataset, int]]:
    """The table inputs ``d`` reads, directly or through the datasets it reads, as (owning dataset, input index);
    each distinct input once. A chained dataset's snapshots are its upstream datasets' snapshots."""
    out: list[tuple[_Dataset, int]] = []
    seen: set[str] = set()

    def walk(x: _Dataset, path: frozenset[str]) -> None:
        for i, inp in enumerate(x.recipe.inputs):
            if isinstance(inp.ref, DatasetRef):
                dep = datasets.get(inp.ref.dataset)
                if dep is not None and dep.id not in path:
                    walk(dep, path | {dep.id})
            elif (k := inp.model_dump_json()) not in seen:
                seen.add(k)
                out.append((x, i))

    walk(d, frozenset({d.id}))
    return out


def _jsonable(df) -> list[list[Any]]:
    return json.loads(df.to_json(orient="split", date_format="iso", default_handler=str, index=False))["data"]


@dataclass
class _Dataset:
    id: str
    name: str
    recipe: Recipe
    meta: dict
    updated_at: str

    @property
    def slug(self) -> str:
        return dataset_slug(self.name)


@dataclass
class _Side:
    expr: exp.Expression  # a table, or a SELECT over one (the input's filter and summary)
    columns: list[str]
    types: dict[str, str]  # column -> number|text|date|bool, from the catalog
    label: str  # how messages and source_table name the input
    snapshot: SnapshotInfo | None = None
    dataset: _Dataset | None = None
    downgraded: bool = False  # a column the catalog typed date/number was copied as text


@dataclass
class _Match:
    stats: MatchStats
    total: int  # exact result size
    inner: int  # rows from matched keys
    max_ln: int  # most left rows sharing one key
    max_rn: int  # most right rows sharing one key
    empty: int  # rows whose key is empty, on both sides

    @property
    def both_repeat(self) -> bool:
        return self.max_ln > 1 and self.max_rn > 1


class _Catalog:
    """The recipe catalog over one workspace state: file tables, database tables and saved datasets."""

    def __init__(self, ctx: _Ctx) -> None:
        self.ctx = ctx

    def columns(self, ref: Ref) -> dict[str, str] | None:
        ctx, svc = self.ctx, self.ctx.svc
        if isinstance(ref, DatasetRef):
            d = ctx.datasets.get(ref.dataset)
            if d is None or ctx.status(d)[0] == "broken":
                return None
            return ctx.views().get(d.slug)
        if svc.is_file_ref(ref):
            return ctx.file_tables().get(ref.table)
        if ref.source == COMBINED_SOURCE:
            return None  # datasets are inputs as {"dataset": id}
        src = svc.session.sources.get(ref.source)
        if src is None:
            # a saved source that is unavailable: the types recorded when a dataset last read the table
            return ctx.stored_types(ref) if ref.source in svc.session.unavailable else None
        return svc.db_types(ref.source, src, ref.table)

    def dataset_inputs(self, dataset_id: str) -> list[Ref]:
        d = self.ctx.datasets.get(dataset_id)
        return [i.ref for i in d.recipe.inputs] if d else []

    def label(self, ref: Ref) -> str:
        if isinstance(ref, TableRef):
            return ref.table
        d = self.ctx.datasets.get(ref.dataset)
        return d.name if d else DELETED_DATASET


@dataclass
class _Ctx:
    """One consistent read of the workspace for one operation (datasets, tables, views, statuses)."""

    svc: CombineService
    datasets: dict[str, _Dataset]
    unloadable: bool = False
    _files: dict[str, dict[str, str]] | None = None
    _views: dict[str, dict[str, str]] | None = None
    _status: dict[str, tuple[DatasetStatus, str | None]] = field(default_factory=dict)

    @property
    def catalog(self) -> _Catalog:
        return _Catalog(self)

    def _columns(self, schema: str) -> dict[str, dict[str, str]]:
        rows = self.svc.session.files.execute(
            "SELECT table_name, column_name, data_type FROM information_schema.columns "
            "WHERE table_catalog = current_database() AND table_schema = ? "
            "AND table_name NOT LIKE '\\_adsci%' ESCAPE '\\' ORDER BY table_name, ordinal_position", [schema])
        out: dict[str, dict[str, str]] = {}
        for t, c, dtype in rows:
            out.setdefault(t, {})[c] = dtype_kind(dtype)
        return out

    def file_tables(self) -> dict[str, dict[str, str]]:
        if self._files is None:
            self._files = self._columns("main") if self.svc.has_files() else {}
        return self._files

    def views(self) -> dict[str, dict[str, str]]:
        if self._views is None:
            self._views = self._columns(VIEW_SCHEMA) if self.svc.has_files() else {}
        return self._views

    def stored_types(self, ref: TableRef) -> dict[str, str] | None:
        for d in self.datasets.values():
            for inp, types in zip(d.recipe.inputs, d.meta.get("col_types") or [], strict=False):
                if inp.ref == ref and types:
                    return types
        return None

    # -- status ---------------------------------------------------------------------------------------------

    def input_problem(self, d: _Dataset, seen: frozenset[str] = frozenset(),
                      pullable: bool = False) -> tuple[str | None, bool]:
        """(why an input is missing, or None; whether any snapshot it reads, directly or not, is truncated).
        With ``pullable``, a lost snapshot whose source is connected isn't missing: it can be pulled again."""
        svc, partial = self.svc, False
        for inp in d.recipe.inputs:
            ref = inp.ref
            if isinstance(ref, DatasetRef):
                dep = self.datasets.get(ref.dataset)
                if dep is None or ref.dataset in seen:
                    return f"Missing input: {DELETED_DATASET}", partial
                problem, dep_partial = self.input_problem(dep, seen | {d.id}, pullable)
                if problem:
                    return problem, partial
                partial = partial or dep_partial
            elif svc.is_file_ref(ref):
                if ref.table not in self.file_tables():
                    return f"Missing input: {ref.table}", partial
            else:
                if ref.source not in svc.session.sources and ref.source not in svc.session.unavailable:
                    return f"Missing input: {ref.table}", partial
                info = svc.snapshots.info(snapshot_key(ref.source, inp))
                if info is None:
                    if pullable and ref.source in svc.session.sources:
                        continue
                    return svc.session.unavailable.get(ref.source) or f"Missing input: {ref.table}", partial
                partial = partial or info.truncated
        return None, partial

    def status(self, d: _Dataset) -> tuple[DatasetStatus, str | None]:
        if d.id in self._status:
            return self._status[d.id]
        problem, partial = self.input_problem(d)
        if problem is None:
            if d.slug not in self.views():
                problem = self.svc.build_errors.get(d.id) or "Edit and save this dataset to rebuild it."
            else:
                try:
                    self.svc.session.files.execute(f"SELECT * FROM {_view(d.slug).sql('duckdb')} LIMIT 0")
                except duckdb.Error as e:
                    problem = f"Couldn't read this dataset: {_first_line(e)}"
        result: tuple[DatasetStatus, str | None] = (
            ("broken", problem) if problem else ("partial", None) if partial else ("ok", None))
        self._status[d.id] = result
        return result

    # -- dependencies ---------------------------------------------------------------------------------------

    def ordered(self) -> list[_Dataset]:
        """Datasets with every dataset after the datasets it reads."""
        out: list[_Dataset] = []
        state: dict[str, int] = {}

        def visit(d: _Dataset) -> None:
            if state.get(d.id):
                return
            state[d.id] = 1
            for inp in d.recipe.inputs:
                if isinstance(inp.ref, DatasetRef) and inp.ref.dataset in self.datasets:
                    visit(self.datasets[inp.ref.dataset])
            state[d.id] = 2
            out.append(d)

        for d in self.datasets.values():
            visit(d)
        return out

    def readers(self, ids: set[str]) -> list[_Dataset]:
        """Datasets that read any of ``ids``, directly or through other datasets (``ids`` themselves excluded)."""
        hit = set(ids)
        out: list[_Dataset] = []
        for d in self.ordered():
            if d.id not in ids and any(isinstance(i.ref, DatasetRef) and i.ref.dataset in hit for i in d.recipe.inputs):
                hit.add(d.id)
                out.append(d)
        return out


class CombineService:
    def __init__(self, session: Session, store: WorkspaceStore, cap: int = DEFAULT_CAP) -> None:
        self.session = session
        self.store = store
        self.wid = session.id
        self.cap = cap
        self._lock = threading.RLock()  # the workspace lock (one service per session)
        self._snaps: SnapshotManager | None = None
        self._source: CombinedDataSource | None = None
        self._row_counts: dict[str, int | None] = {}  # view -> rows, cached at save/refresh/restore
        self._db_types: dict[tuple[str, str], dict[str, str] | None] = {}
        self._refresh_errors: dict[str, str] = {}  # snapshot key -> last refresh error (kept in memory only)
        self.build_errors: dict[str, str] = {}  # dataset id -> why its view couldn't be built

    # -- plumbing -------------------------------------------------------------------------------------------

    @property
    def snapshots(self) -> SnapshotManager:
        """The snapshot manager of the session's files source; a new one when that source is replaced."""
        files = self.session.files
        if self._snaps is None or self._snaps.files is not files:
            self._snaps = SnapshotManager(files, self.store, self.wid, self.cap)
        return self._snaps

    def has_files(self) -> bool:
        return isinstance(self.session.sources.get("files"), FileDataSource) or (self.session.dir / "files.duckdb").exists()

    def is_file_ref(self, ref: TableRef) -> bool:
        return isinstance(self.session.sources.get(ref.source), FileDataSource)

    def _register_source(self) -> None:
        files = self.session.files
        current = self.session.sources.get(COMBINED_SOURCE)
        if current is self._source and self._source is not None and self._source.files is files:
            return
        if current is not None:
            current.close()
        self._source = CombinedDataSource(files, row_counts=lambda: self._row_counts)
        self.session.sources[COMBINED_SOURCE] = self._source

    def _ctx(self) -> _Ctx:
        datasets: dict[str, _Dataset] = {}
        unloadable = False
        for row in self.store.datasets(self.wid):
            try:
                recipe = Recipe.model_validate(row["recipe"])
            except ValueError as e:
                log.warning("Workspace %s: combined dataset %s could not be loaded (%s)", self.wid, row["id"], e)
                unloadable = True
                continue
            datasets[row["id"]] = _Dataset(row["id"], row["name"], recipe, row.get("meta") or {}, row["updated_at"])
        return _Ctx(self, datasets, unloadable)

    def catalog(self) -> _Catalog:
        return self._ctx().catalog

    def db_types(self, source: str, src: Any, table: str) -> dict[str, str] | None:
        """Column -> type of a database table: its declared types, except that TEXT columns holding only ISO
        dates (SQLite stores dates as text) are dates. Cached per table until a refresh."""
        key = (source, table)
        if key not in self._db_types:
            self._db_types[key] = self._read_db_types(src, table)
        return self._db_types[key]

    @staticmethod
    def _read_db_types(src: Any, table: str) -> dict[str, str] | None:
        try:
            info = next((t for t in src.schema() if t.name == table), None)
        except Exception:  # noqa: BLE001 - any driver error means the table can't be described now
            return None
        if info is None:
            return None
        types = {c.name: dtype_kind(c.dtype) for c in info.columns}
        text = [c for c, kind in types.items() if kind == "text"]
        if text:
            try:
                sample = src.query(select_all_sql(table, src.dialect, TYPE_SAMPLE_ROWS), limit=TYPE_SAMPLE_ROWS)
            except Exception:  # noqa: BLE001 - keep the declared types
                return types
            for c in text:
                if c not in sample.columns:
                    continue
                values = sample[c].dropna().astype(str).str.strip()
                values = values[values != ""]
                if len(values) and values.map(lambda v: bool(_ISO_DATE.fullmatch(v))).all():
                    types[c] = "date"
        return types

    # -- sides ----------------------------------------------------------------------------------------------

    def _label(self, ctx: _Ctx, ref: Ref) -> str:
        return ctx.catalog.label(ref)

    def _side(self, ctx: _Ctx, inp: Input, col_types: dict[str, str] | None, *, preview: bool) -> _Side:
        ref, types = inp.ref, col_types or {}
        label = self._label(ctx, ref)
        snapshot = dataset = None
        if isinstance(ref, DatasetRef) or self.is_file_ref(ref):
            if isinstance(ref, DatasetRef):
                dataset = ctx.datasets[ref.dataset]
                base = _view(dataset.slug)
            else:
                base = exp.Table(this=_quoted(ref.table), db=exp.to_identifier("main"))
            expr: exp.Expression = input_select(base, inp, col_types=types) if inp.filter or inp.summarize else base
        else:
            snapshot = self._snapshot(ref, inp, col_types, preview=preview)
            expr = self.snapshots.table(snapshot.key)
        probe = exp.select("*").from_(_rel(expr, "s"))
        described = self.session.files.execute(f"DESCRIBE {probe.sql('duckdb')}")
        side = _Side(expr, [str(r[0]) for r in described], output_types(inp, types), label, snapshot, dataset)
        if snapshot is not None:
            self._downgrade(ref, side, {str(r[0]): dtype_kind(str(r[1])) for r in described})
        return side

    def _downgrade(self, ref: TableRef, side: _Side, actual: dict[str, str]) -> None:
        """A database column typed date or number from a sample can hold other text further down (the copy keeps
        it as text then). Use the copy's real type for the side, and for the table in the catalog cache."""
        cached = self._db_types.get((ref.source, ref.table))
        for col, kind in actual.items():
            if kind == "text" and side.types.get(col) in ("date", "number"):
                side.types[col] = "text"
                side.downgraded = True
                if cached and col in cached:
                    cached[col] = "text"

    def _snapshot(self, ref: TableRef, inp: Input, col_types: dict[str, str] | None, *, preview: bool) -> SnapshotInfo:
        src = self.session.sources.get(ref.source)
        mgr = self.snapshots
        if src is None and mgr.info(snapshot_key(ref.source, inp)) is None:
            reason = self.session.unavailable.get(ref.source)
            raise RecipeError([f"Couldn't copy {ref.table}: {reason}" if reason else f"Missing input: {ref.table}"])
        try:
            return mgr.ensure(ref.source, src, inp, preview=preview, col_types=col_types)
        except SnapshotError as e:
            raise RecipeError([f"Couldn't copy {ref.table}: {e}"]) from None

    def _sides(self, ctx: _Ctx, recipe: Recipe, col_types: list[dict[str, str] | None], *, preview: bool) -> list[_Side]:
        return [self._side(ctx, inp, ct, preview=preview) for inp, ct in zip(recipe.inputs, col_types, strict=True)]

    @staticmethod
    def _body(recipe: Recipe, sides: list[_Side]) -> exp.Expression:
        right = sides[1].label if recipe.kind == "join" else ""
        return combine_select(recipe, [s.expr for s in sides], [s.columns for s in sides], right,
                              input_types=[s.types for s in sides], labels=[s.label for s in sides])

    # -- matching -------------------------------------------------------------------------------------------

    def _match(self, recipe: Recipe, sides: list[_Side]) -> _Match:
        """Match stats and the exact result size, from per-key counts (the join itself never runs)."""
        left, right = sides

        def grouped(side: _Side, alias: str, names: list[str]) -> tuple[str, str]:
            keys = [key_expr(n, alias, recipe.normalize, side.types.get(n)) for n in names]
            q = exp.select(*[exp.alias_(k, f"k{i}") for i, k in enumerate(keys)],
                           exp.alias_(exp.Count(this=exp.Star()), "n"))
            q = q.from_(_rel(side.expr, alias)).group_by(*[k.copy() for k in keys])
            nulls = " OR ".join(f"k{i} IS NULL" for i in range(len(keys)))
            return q.sql("duckdb"), nulls

        lsql, lnull = grouped(left, "l", [p.left for p in recipe.keys])
        rsql, rnull = grouped(right, "r", [p.right for p in recipe.keys])
        on = " AND ".join(f"l.k{i} = r.k{i}" for i in range(len(recipe.keys)))
        # every piece of text here is built from sqlglot trees or constants; no user text is pasted
        sql = (
            f"WITH l AS ({lsql}), r AS ({rsql}), m AS (SELECT l.n AS ln, r.n AS rn FROM l JOIN r ON {on}) "
            "SELECT (SELECT coalesce(sum(n), 0) FROM l), (SELECT coalesce(sum(n), 0) FROM r), "
            "coalesce(sum(ln), 0), coalesce(sum(rn), 0), coalesce(sum(ln * rn), 0), coalesce(max(rn), 0), "
            f"coalesce(max(ln), 0), (SELECT coalesce(sum(n), 0) FROM l WHERE {lnull}), "
            f"(SELECT coalesce(sum(n), 0) FROM r WHERE {rnull}) FROM m"
        )
        lt, rt, lm, rm, inner, max_rn, max_ln, lnulls, rnulls = (int(v) for v in self.session.files.execute(sql)[0])
        total = inner + (lt - lm if recipe.keep in ("left", "all") else 0) + (rt - rm if recipe.keep == "all" else 0)
        stats = MatchStats(left_matched=lm, left_total=lt, right_matched=rm, right_total=rt, max_fanout=max_rn)
        return _Match(stats, total, inner, max_ln, max_rn, lnulls + rnulls)

    def _match_warnings(self, recipe: Recipe, sides: list[_Side], m: _Match) -> list[str]:
        """Ruling R7: say which side repeats, and only warn about a many-to-one lookup when totals would be
        counted again (the right side carries measures)."""
        left, right = sides
        st = m.stats
        warnings: list[str] = []
        if m.both_repeat:
            expected = st.left_total + (st.right_total - st.right_matched if recipe.keep == "all" else 0)
            warnings.append(f"Keys repeat on both sides: about {m.total:,} rows instead of {expected:,}. "
                            "Summarize one side first.")
        elif m.max_rn > 1:
            warnings.append(f"Some {left.label} rows appear up to {m.max_rn:,} times because {right.label} has "
                            "repeated keys.")
        elif m.max_ln > 1:
            measures = self._measures(recipe, right, recipe.inputs[1])
            if measures:
                n = round(m.inner / st.right_matched) if st.right_matched else m.max_ln
                n = n if n > 1 else m.max_ln
                warnings.append(f"Each {right.label} row is repeated for about {n:,} {left.label} rows, so totals of "
                                f"{', '.join(measures)} will be counted {n:,} times. Summarize {left.label} first?")
        if m.empty:
            warnings.append("1 row has an empty key and won't match." if m.empty == 1
                            else f"{m.empty:,} rows have an empty key and won't match.")
        return warnings

    def _measures(self, recipe: Recipe, side: _Side, inp: Input) -> list[str]:
        """The right side's measure columns: a summary's measures, else its numeric non-key columns that aren't
        id-like. A lookup on an id key (an entity such as a customer) carries attributes, not measures."""
        keys = {p.right for p in recipe.keys}
        if inp.summarize is not None:
            return [n for n in (_measure_name(m) for m in inp.summarize.measures) if n not in keys and n in side.columns]
        numeric = [c for c in side.columns if side.types.get(c) == "number" and c not in keys]
        if not numeric:
            return []
        sample = self.session.files.fetch_df(
            exp.select("*").from_(_rel(side.expr, "s")).limit(TYPE_SAMPLE_ROWS).sql("duckdb"))
        if all(semantic_type(sample[k]) == "id" for k in keys if k in sample.columns):
            return []
        return [c for c in numeric if semantic_type(sample[c]) != "id"]

    def _side_warnings(self, ctx: _Ctx, sides: list[_Side]) -> list[str]:
        out = []
        for s in sides:
            if s.snapshot is not None and s.snapshot.truncated:
                out.append(f"{s.label} is a partial snapshot: only the first {s.snapshot.rows:,} rows were copied.")
            elif s.dataset is not None and ctx.status(s.dataset)[0] == "partial":
                out.append(f"{s.label} is based on a partial snapshot.")
        return out

    @staticmethod
    def _stack_warnings(sides: list[_Side]) -> list[str]:
        conflicts = stack_conflicts([s.columns for s in sides], [s.types for s in sides])
        if not conflicts:
            return []
        verb = "has" if len(conflicts) == 1 else "have"
        return [f"{', '.join(conflicts)} {verb} different types across tables, so they're combined as text."]

    # -- validation -----------------------------------------------------------------------------------------

    def _validate(self, ctx: _Ctx, recipe: Recipe, self_id: str | None, *, check_name: bool) -> list[str]:
        msgs = validate_recipe(recipe, ctx.catalog, self_id=self_id)
        for inp in recipe.inputs:  # an unavailable source says why rather than "Missing input"
            ref = inp.ref
            reason = isinstance(ref, TableRef) and self.session.unavailable.get(ref.source)
            if reason:
                msgs = [reason if m == f"Missing input: {ref.table}" else m for m in msgs]
        msgs = list(dict.fromkeys(msgs))
        if check_name:
            slug = dataset_slug(recipe.name)
            for d in ctx.datasets.values():
                if d.id != self_id and d.slug == slug:
                    msgs.append(f"A combined dataset named {d.name} already exists. Pick another name.")
        return msgs

    def _col_types(self, ctx: _Ctx, recipe: Recipe) -> list[dict[str, str] | None]:
        return [ctx.catalog.columns(i.ref) for i in recipe.inputs]

    def _checked_sides(self, recipe: Recipe, self_id: str | None, *, check_name: bool,
                       ) -> tuple[_Ctx, list[dict[str, str] | None], list[_Side]]:
        """Validate, then build the sides from preview copies. When a copy shows a column the catalog typed
        date or number is really text, validate again with the real type, so it can't reach the SQL."""
        ctx = self._ctx()
        msgs = self._validate(ctx, recipe, self_id, check_name=check_name)
        if msgs:
            raise RecipeError(msgs)
        col_types = self._col_types(ctx, recipe)
        sides = self._sides(ctx, recipe, col_types, preview=True)
        if any(s.downgraded for s in sides):
            ctx = self._ctx()
            msgs = self._validate(ctx, recipe, self_id, check_name=check_name)
            if msgs:
                raise RecipeError(msgs)
            col_types = self._col_types(ctx, recipe)
        return ctx, col_types, sides

    # -- public: read ---------------------------------------------------------------------------------------

    def list(self) -> list[DatasetOut]:
        if not self.store.datasets(self.wid):
            return []
        with self._lock:
            ctx = self._ctx()
            return [self._out(ctx, d) for d in ctx.datasets.values()]

    def _out(self, ctx: _Ctx, d: _Dataset) -> DatasetOut:
        status, problem = ctx.status(d)
        snaps: list[SnapshotInfo] = []
        for owner, i in _table_inputs(ctx.datasets, d) if self.has_files() else []:
            inp = owner.recipe.inputs[i]
            if isinstance(inp.ref, TableRef) and not self.is_file_ref(inp.ref):
                info = self.snapshots.info(snapshot_key(inp.ref.source, inp))
                if info is not None:
                    error = self._refresh_errors.get(info.key)
                    snaps.append(info.model_copy(update={"error": error}) if error else info)
        rows = d.meta.get("rows") if status != "broken" else None
        return DatasetOut(id=d.id, name=d.name, slug=d.slug, recipe=d.recipe, status=status, problem=problem,
                          rows=rows, snapshots=snaps, updated_at=d.updated_at)

    def used_by(self, source: str) -> list[str]:
        """Names of the datasets that read ``source``, directly or through another dataset."""
        if not self.store.datasets(self.wid):
            return []
        with self._lock:
            ctx = self._ctx()
            return [d.name for d in self._users(ctx, source)]

    @staticmethod
    def _users(ctx: _Ctx, source: str) -> list[_Dataset]:
        direct = {d.id for d in ctx.datasets.values()
                  if any(isinstance(i.ref, TableRef) and i.ref.source == source for i in d.recipe.inputs)}
        hit = direct | {d.id for d in ctx.readers(direct)}
        return [d for d in ctx.datasets.values() if d.id in hit]

    # -- public: what other features read (briefing, prompt, data map, suggestions) ---------------------------

    def state(self) -> list[list[Any]]:
        """Per dataset: id, its recipe as canonical JSON and the ``taken_at`` of the snapshots it reads. Store reads
        only (no DuckDB), so the briefing can fingerprint it cheaply; an edit or a refresh changes it."""
        rows = self.store.datasets(self.wid)
        if not rows:
            return []
        snaps = self.store.snapshots(self.wid)
        out: list[list[Any]] = []
        for row in rows:
            taken: list[str] = []
            try:
                recipe = Recipe.model_validate(row["recipe"])
            except ValueError:
                recipe = None
            for inp in recipe.inputs if recipe else []:
                if isinstance(inp.ref, TableRef):
                    info = snaps.get(snapshot_key(inp.ref.source, inp))
                    if info is not None:
                        taken.append(str(info["taken_at"]))
            out.append([row["id"], json.dumps(row["recipe"], sort_keys=True), sorted(taken)])
        return sorted(out)

    def inputs_by_view(self) -> dict[str, list[tuple[str, str]]]:
        """View name -> the (source, table) of each direct input; a dataset input is ``("combined", its view)``."""
        ctx = self._ctx()
        out: dict[str, list[tuple[str, str]]] = {}
        for d in ctx.datasets.values():
            refs: list[tuple[str, str]] = []
            for inp in d.recipe.inputs:
                if isinstance(inp.ref, DatasetRef):
                    dep = ctx.datasets.get(inp.ref.dataset)
                    if dep is not None:
                        refs.append((COMBINED_SOURCE, dep.slug))
                else:
                    refs.append((inp.ref.source, inp.ref.table))
            out[d.slug] = refs
        return out

    def describe(self) -> dict[str, str]:
        """View name -> ``<name>: <recipe summary>; snapshot <time>`` for every dataset whose view exists.

        Lock-free and DuckDB-free (the prompt is built while a save may hold the workspace lock during a long pull):
        it reads the store and the view row counts cached at the last save, refresh, restore or delete."""
        rows = self.store.datasets(self.wid)
        if not rows:
            return {}
        built = self._row_counts  # replaced whole, never mutated: a consistent read without the lock
        snaps = self.store.snapshots(self.wid)
        ctx = self._ctx()
        partial: dict[str, bool] = {}

        def cut(d: _Dataset, seen: frozenset[str] = frozenset()) -> bool:
            if d.id not in partial:
                hit = False
                for inp in d.recipe.inputs:
                    if isinstance(inp.ref, DatasetRef):
                        dep = ctx.datasets.get(inp.ref.dataset)
                        hit = hit or (dep is not None and dep.id not in seen and cut(dep, seen | {d.id}))
                    else:
                        hit = hit or bool((snaps.get(snapshot_key(inp.ref.source, inp)) or {}).get("truncated"))
                partial[d.id] = hit
            return partial[d.id]

        out: dict[str, str] = {}
        for d in ctx.datasets.values():
            if d.slug not in built:
                continue  # no view: broken or not built yet, so the agent can't query it
            line = f"{d.name}: {recipe_summary(d.recipe, ctx.catalog.label)}"
            taken = self._taken(ctx, snaps, d)
            if taken:
                line += f"; snapshot {_stamp(taken)}"
            if cut(d):
                line += "; partial (a database input was cut at the row cap, so totals are incomplete)"
            out[d.slug] = line
        return out

    @staticmethod
    def _taken(ctx: _Ctx, snaps: dict[str, dict], d: _Dataset) -> datetime | None:
        """When the oldest database snapshot ``d`` reads (directly or through other datasets) was taken."""
        taken: list[datetime] = []
        for owner, i in _table_inputs(ctx.datasets, d):
            inp = owner.recipe.inputs[i]
            info = snaps.get(snapshot_key(inp.ref.source, inp)) if isinstance(inp.ref, TableRef) else None
            if info is not None:
                taken.append(datetime.fromisoformat(str(info["taken_at"])))
        return min(taken) if taken else None

    def snapshot_times(self) -> dict[str, datetime]:
        """View name -> when the oldest database snapshot it reads was taken, for datasets that read one. Store reads
        only, like ``describe``."""
        rows = self.store.datasets(self.wid)
        if not rows:
            return {}
        snaps = self.store.snapshots(self.wid)
        ctx = self._ctx()
        return {d.slug: t for d in ctx.datasets.values() if (t := self._taken(ctx, snaps, d)) is not None}

    def column_types(self, ref: Ref) -> dict[str, str]:
        """Column -> ``number|text|date|bool`` of a table or dataset, in table order, as recipes are validated
        against them (a database's ISO text dates are dates). The combine UI types its controls from this. Raises
        RecipeError when the input isn't known."""
        ctx = self._ctx()
        types = ctx.catalog.columns(ref)
        if types is None:
            reason = isinstance(ref, TableRef) and self.session.unavailable.get(ref.source)
            raise RecipeError([reason or f"Missing input: {ctx.catalog.label(ref)}"])
        return dict(types)

    def stored_types(self, ref: TableRef) -> dict[str, str] | None:
        """The column types recorded for ``ref`` when a dataset last read it (for a source that is unavailable)."""
        return self._ctx().stored_types(ref)

    def sample(self, ref: Ref, rows: int = SAMPLE_ROWS) -> pd.DataFrame:
        """Up to ``rows`` rows of a table or dataset, spread over the table (random order when the engine can),
        through the source's guarded ``query``, with columns typed as the catalog types them (ISO text dates
        become dates). Raises RecipeError when the table can't be read."""
        ctx = self._ctx()
        label = ctx.catalog.label(ref)
        if isinstance(ref, TableRef) and ref.source in self.session.unavailable:
            raise RecipeError([self.session.unavailable[ref.source]])
        types = ctx.catalog.columns(ref)
        if types is None:
            raise RecipeError([f"Missing input: {label}"])
        if isinstance(ref, DatasetRef):
            with self._lock:
                self._register_source()
                src: Any = self.session.sources[COMBINED_SOURCE]
            table, quote_all = ctx.datasets[ref.dataset].slug, True
        else:
            src = self.session.sources[ref.source]
            table, quote_all = ref.table, self.is_file_ref(ref)
        # SQL Server evaluates RAND() once per query, so its rows would come back in table order: NEWID() differs per row
        shuffle = exp.Anonymous(this="NEWID") if src.dialect == "tsql" else exp.Rand()
        spread = exp.select("*").from_(table_expr(table, quote_all)).order_by(shuffle).limit(rows)
        try:
            df = src.query(spread.sql(dialect=src.dialect), limit=rows)
        except Exception:  # noqa: BLE001 - an engine without a usable random(): the first rows will do
            try:
                df = src.query(select_all_sql(table, src.dialect, rows, quote_all=quote_all), limit=rows)
            except Exception as e:  # noqa: BLE001 - shown to the user, scrubbed
                raise RecipeError([f"Couldn't read {label}: {describe_error(src, e)}"]) from None
        return coerce_frame(df, types)

    def _pull_keys(self, recipe: Recipe) -> list[str]:
        """Snapshot keys of ``recipe``'s database inputs (the ones that are pulled)."""
        return [snapshot_key(i.ref.source, i) for i in recipe.inputs
                if isinstance(i.ref, TableRef) and not self.is_file_ref(i.ref) and i.ref.source != COMBINED_SOURCE]

    def _prefetch(self, recipe: Recipe, self_id: str | None) -> None:
        """Pull the preview copies of ``recipe``'s database inputs without the workspace lock, so the locked part
        of a preview or save finds them cached. A recipe that doesn't validate pulls nothing: the locked part
        reports why. A failed pull raises its RecipeError now rather than pulling a second time under the lock."""
        ctx = self._ctx()
        if self._validate(ctx, recipe, self_id, check_name=False):
            return
        for inp, types in zip(recipe.inputs, self._col_types(ctx, recipe), strict=True):
            ref = inp.ref
            if isinstance(ref, TableRef) and not self.is_file_ref(ref) and ref.source != COMBINED_SOURCE:
                self._snapshot(ref, inp, types, preview=True)

    def preview(self, recipe: Recipe, id: str | None = None) -> PreviewOut:  # noqa: A002 - the dataset being edited
        """Rows, size, match stats and warnings for ``recipe``, from preview snapshots; no view is created.
        ``id`` is the dataset being edited, so including itself is refused."""
        with self.snapshots.pinned(self._pull_keys(recipe)):
            self._prefetch(recipe, id)
            return self._preview(recipe, id)

    def _preview(self, recipe: Recipe, id: str | None) -> PreviewOut:  # noqa: A002
        with self._lock:
            try:
                ctx, _, sides = self._checked_sides(recipe, id, check_name=False)
                body = self._body(recipe, sides)
                warnings = self._side_warnings(ctx, sides)
                if recipe.kind == "join":
                    m = self._match(recipe, sides)
                    match, total = m.stats, m.total
                    warnings += self._match_warnings(recipe, sides, m)
                    if total > EXPLOSION_LIMIT:
                        warnings.append(explosion_message(total, m.both_repeat))
                else:
                    match = MatchStats()
                    total = int(self.session.files.execute(f"SELECT count(*) FROM ({body.sql('duckdb')})")[0][0])
                    warnings += self._stack_warnings(sides)
                df = self.session.files.fetch_df(
                    exp.select("*").from_(_rel(body, "p")).limit(PREVIEW_ROWS).sql("duckdb"))
            except duckdb.Error as e:
                raise _combine_error(e) from None
            columns = [str(c) for c in df.columns]
            old = ctx.datasets.get(id) if id is not None else None
            removed, added, breaks = self._column_change(ctx, old, columns)
            return PreviewOut(columns=columns, rows=_jsonable(df), row_count=total, match=match, warnings=warnings,
                              estimated_rows=total, removed_columns=removed, added_columns=added,
                              breaks=[d.name for d in breaks])

    # -- column changes -------------------------------------------------------------------------------------

    def _column_change(self, ctx: _Ctx, old: _Dataset | None, after: list[str],
                       ) -> tuple[list[str], list[str], list[_Dataset]]:
        """What an edit of ``old`` does to its output columns (now ``after``): (removed, added, the datasets that
        would break). Nothing for a new dataset, or one whose view isn't built (its columns are unknown)."""
        before = ctx.views().get(old.slug) if old is not None else None
        if old is None or before is None:
            return [], [], []
        removed = [c for c in before if c not in after]
        added = [c for c in after if c not in before]
        return removed, added, self._breaking(ctx, old.id, set(removed)) if removed else []

    @staticmethod
    def _breaking(ctx: _Ctx, did: str, removed: set[str]) -> list[_Dataset]:
        """The datasets that would break if dataset ``did`` lost the columns ``removed``: those naming a lost column
        of an input (in a filter, summary or join key), then everything built on them. A reader that names none
        is rebuilt without the column, so it passes the loss on to its own readers (when it doesn't summarize)."""
        lost: dict[str, set[str]] = {did: removed}
        broken: list[_Dataset] = []
        for d in ctx.readers({did}):
            hit, passed = False, set()
            for i, inp in enumerate(d.recipe.inputs):
                if not isinstance(inp.ref, DatasetRef):
                    continue
                dep = inp.ref.dataset
                if any(b.id == dep for b in broken):
                    hit = True
                elif dep in lost:
                    if columns_read(d.recipe, i) & lost[dep]:
                        hit = True
                    elif inp.summarize is None:
                        passed |= lost[dep]
            if hit:
                broken.append(d)
            elif passed:
                lost[d.id] = passed
        return broken

    def _columns(self, body: exp.Expression) -> list[str]:
        return [str(r[0]) for r in self.session.files.execute(
            f"DESCRIBE {exp.select('*').from_(_rel(body, 'p')).sql('duckdb')}")]

    # -- public: write --------------------------------------------------------------------------------------

    def create(self, recipe: Recipe) -> DatasetOut:
        return self._save(None, recipe)

    def update(self, id: str, recipe: Recipe, confirm_breaking: bool = False) -> DatasetOut:  # noqa: A002
        """Save an edit. One that removes columns other datasets read raises BreakingEdit (nothing is saved) unless
        ``confirm_breaking``; then those datasets show as Broken, saying which column is missing."""
        return self._save(id, recipe, confirm_breaking)

    def _save(self, id: str | None, recipe: Recipe, confirm_breaking: bool = False) -> DatasetOut:  # noqa: A002
        with self.snapshots.pinned(self._pull_keys(recipe)):
            self._prefetch(recipe, id)
            return self._save_locked(id, recipe, confirm_breaking)

    def _save_locked(self, id: str | None, recipe: Recipe, confirm_breaking: bool) -> DatasetOut:  # noqa: A002
        with self._lock:
            old = None
            if id is not None:
                old = self._ctx().datasets.get(id)
                if old is None:
                    raise KeyError(id)
            try:
                ctx, col_types, sides = self._checked_sides(recipe, id, check_name=True)
                if recipe.kind == "join":  # the guard runs on the preview copies, before anything is saved
                    m = self._match(recipe, sides)
                    if m.total > EXPLOSION_LIMIT:
                        raise RecipeError([explosion_message(m.total, m.both_repeat)])
                if old is not None and not confirm_breaking:
                    removed, _, broken = self._column_change(ctx, old, self._columns(self._body(recipe, sides)))
                    if broken:
                        raise BreakingEdit([d.name for d in broken], removed)
                sides = self._sides(ctx, recipe, col_types, preview=False)  # promotes every database input to snap
                slug = dataset_slug(recipe.name)
                self._create_view(slug, recipe, sides)
                rows = self._count(slug)
            except duckdb.Error as e:
                raise _combine_error(e) from None
            did = id or secrets.token_hex(8)
            if old is not None and old.slug != slug:
                self._drop_view(old.slug)
            self.store.put_dataset(self.wid, did, recipe.name, recipe.model_dump(mode="json"),
                                   meta={"rows": rows, "col_types": col_types})
            self.build_errors.pop(did, None)
            ctx = self._ctx()
            if old is not None:
                self._rebuild(ctx, ctx.readers({did}))
                ctx = self._ctx()
            self._gc(ctx)
            self._register_source()
            self._set_counts(ctx)
            return self._out(self._ctx(), ctx.datasets[did])

    def delete(self, id: str) -> None:  # noqa: A002
        with self._lock:
            ctx = self._ctx()
            d = ctx.datasets.get(id)
            if d is None:
                raise KeyError(id)
            readers = ctx.readers({id})
            self._drop_view(d.slug)
            for r in readers:  # they read a view that is gone: broken until edited
                self._drop_view(r.slug)
            self.store.delete_dataset(self.wid, id)
            self.build_errors.pop(id, None)
            ctx = self._ctx()
            self._gc(ctx)
            self._set_counts(ctx)

    def _refresh_inputs(self, ctx: _Ctx, targets: list[_Dataset],
                        ) -> list[tuple[str, TableRef, Input, dict[str, str] | None]]:
        """(key, ref, input, column types) of each database input to pull again for ``targets``, once per key.
        A chained dataset refreshes the snapshots of the datasets it is built on."""
        out, seen = [], set()
        for d in targets:
            for owner, i in _table_inputs(ctx.datasets, d):
                inp = owner.recipe.inputs[i]
                ref = inp.ref
                if not isinstance(ref, TableRef) or self.is_file_ref(ref):
                    continue
                key = snapshot_key(ref.source, inp)
                if key not in seen:
                    seen.add(key)
                    out.append((key, ref, inp, self._stored_col_types(ctx, owner)[i]))
        return out

    def _targets(self, ctx: _Ctx, id: str | None) -> list[_Dataset]:  # noqa: A002
        if id is not None and id not in ctx.datasets:
            raise KeyError(id)
        return [ctx.datasets[id]] if id is not None else list(ctx.datasets.values())

    def _prepull(self, id: str | None) -> dict[str, tuple[pd.DataFrame, bool] | SnapshotError]:  # noqa: A002
        """Pull every input a refresh of ``id`` needs, side by side and without the workspace lock, so other work
        in the workspace carries on meanwhile. The locked part only writes the rows (and pulls any input that a
        concurrent edit added since)."""
        try:
            items = self._refresh_inputs(ctx := self._ctx(), self._targets(ctx, id))
        except KeyError:
            return {}  # the locked part says so
        jobs = [(key, src, inp, types) for key, ref, inp, types in items
                if (src := self.session.sources.get(ref.source)) is not None]

        def pull(job):
            key, src, inp, types = job
            try:
                return key, self.snapshots.pull(src, inp, types)
            except SnapshotError as e:
                return key, e

        if len(jobs) <= 1:
            return dict(map(pull, jobs))
        with ThreadPoolExecutor(max_workers=min(len(jobs), REFRESH_WORKERS)) as pool:
            return dict(pool.map(pull, jobs))

    def refresh(self, id: str | None = None) -> list[DatasetOut]:  # noqa: A002
        """Pull the database inputs of dataset ``id`` (every dataset when None) again and rebuild the views.
        A failed pull keeps the old snapshot; its error stays on the dataset until a refresh succeeds."""
        pulled = self._prepull(id)
        with self._lock:
            ctx = self._ctx()
            targets = self._targets(ctx, id)
            self._db_types.clear()
            done: set[str] = set()
            for key, ref, inp, types in self._refresh_inputs(ctx, targets):
                done.add(key)
                self._refresh_one(key, ref, inp, types, pulled.get(key))
            ctx = self._ctx()
            ids = {d.id for d in targets}
            ids |= {d.id for d in ctx.datasets.values()  # other datasets reading a snapshot that just changed
                    if any(isinstance(i.ref, TableRef) and snapshot_key(i.ref.source, i) in done for i in d.recipe.inputs)}
            ids |= {r.id for r in ctx.readers(ids)}
            self._rebuild(ctx, [d for d in ctx.ordered() if d.id in ids])
            ctx = self._ctx()
            self._register_source()
            self._set_counts(ctx)
            return [self._out(ctx, ctx.datasets[d.id]) for d in targets]

    def _refresh_one(self, key: str, ref: TableRef, inp: Input, col_types: dict[str, str] | None,
                     pulled: tuple[pd.DataFrame, bool] | SnapshotError | None = None) -> None:
        src = self.session.sources.get(ref.source)
        if src is None:
            reason = self.session.unavailable.get(ref.source)
            if reason:  # removed sources simply stay broken
                self._refresh_errors[key] = reason
            return
        try:
            info = self.snapshots.refresh(key, src, inp, col_types=col_types, pulled=pulled)
        except SnapshotError as e:  # no snapshot to fall back on
            self._refresh_errors[key] = str(e)
            return
        if info.error:
            self._refresh_errors[key] = info.error
        else:
            self._refresh_errors.pop(key, None)

    def restore(self) -> None:
        """Recreate missing views from the saved recipes (pulling a lost snapshot again when its source is
        available) and cache row counts. Called when a session is built; never raises for one bad dataset."""
        if not self.store.datasets(self.wid):
            return
        with self._lock:
            ctx = self._ctx()
            self._register_source()
            todo = []
            for d in ctx.ordered():
                lost = any(isinstance(i.ref, TableRef) and not self.is_file_ref(i.ref)
                           and self.snapshots.info(snapshot_key(i.ref.source, i)) is None for i in d.recipe.inputs)
                if lost or d.slug not in ctx.views():
                    todo.append(d)
            if todo:
                ids = {d.id for d in todo}
                ids |= {r.id for r in ctx.readers(ids)}
                self._rebuild(ctx, [d for d in ctx.ordered() if d.id in ids])
                ctx = self._ctx()
            self._set_counts(ctx)

    def mark_broken_for(self, source: str) -> list[str]:
        """After ``source`` is removed: drop the views of the datasets that read it (directly or not), so nothing
        queries them. Their recipes and snapshots stay; they list as broken. Returns their names."""
        if not self.store.datasets(self.wid):
            return []
        with self._lock:
            ctx = self._ctx()
            users = self._users(ctx, source)
            for d in users:
                self._drop_view(d.slug)
            self._set_counts(self._ctx())
            return [d.name for d in users]

    def source_changed(self, source: str) -> None:
        """After ``source`` is added again, reconnected or re-read, or (``files``) gets an upload: rebuild the
        datasets that read it, directly or not, from their kept snapshots (nothing is pulled while a snapshot is
        there). A dataset broken when the source went comes back, and row counts match the tables again."""
        if not self.store.datasets(self.wid) or not self.has_files():
            return
        with self._lock:
            self._db_types = {k: v for k, v in self._db_types.items() if k[0] != source}  # read the types again
            ctx = self._ctx()
            ids = {d.id for d in self._users(ctx, source)}
            if ids:
                self._rebuild(ctx, [d for d in ctx.ordered() if d.id in ids])
                ctx = self._ctx()
            self._register_source()
            self._set_counts(ctx)

    def gc(self) -> None:
        """Drop the saved snapshots no dataset reads (after Duplicate, for example)."""
        with self._lock:
            self._gc(self._ctx())

    # -- view building --------------------------------------------------------------------------------------

    def _stored_col_types(self, ctx: _Ctx, d: _Dataset) -> list[dict[str, str] | None]:
        stored = d.meta.get("col_types")
        if isinstance(stored, list) and len(stored) == len(d.recipe.inputs):
            return stored
        return self._col_types(ctx, d.recipe)  # a row saved without types

    def _create_view(self, slug: str, recipe: Recipe, sides: list[_Side]) -> None:
        body = self._body(recipe, sides)
        create = exp.Create(this=_view(slug), kind="VIEW", replace=True, expression=body)
        self.session.files.execute(create.sql(dialect="duckdb"))

    def _drop_view(self, slug: str) -> None:
        if self.has_files():
            self.session.files.execute(f"DROP VIEW IF EXISTS {_view(slug).sql('duckdb')}")

    def _count(self, slug: str) -> int:
        return int(self.session.files.execute(f"SELECT count(*) FROM {_view(slug).sql('duckdb')}")[0][0])

    def _rebuild(self, ctx: _Ctx, datasets: list[_Dataset]) -> None:
        """Recreate the views of ``datasets`` (in order) from their recipes and recount their rows."""
        for d in datasets:
            ctx = self._ctx()  # an earlier rebuild in this loop may have changed a view this one reads
            d = ctx.datasets[d.id]
            problem, _ = ctx.input_problem(d, pullable=True)
            if problem:
                self._drop_view(d.slug)
                continue
            problem = self._unbuildable(ctx, d)
            if problem:
                self.build_errors[d.id] = problem
                self._drop_view(d.slug)
                continue
            try:
                sides = self._sides(ctx, d.recipe, self._stored_col_types(ctx, d), preview=False)
                self._create_view(d.slug, d.recipe, sides)
                rows = self._count(d.slug)
            except (RecipeError, duckdb.Error) as e:
                log.warning("Workspace %s: combined dataset %s could not be rebuilt (%s)", self.wid, d.id, e)
                self.build_errors[d.id] = f"Couldn't rebuild this dataset: {_first_line(e)}"
                self._drop_view(d.slug)
                continue
            self.build_errors.pop(d.id, None)
            if rows != d.meta.get("rows"):
                self.store.set_dataset_meta(self.wid, d.id, {**d.meta, "rows": rows})

    def _unbuildable(self, ctx: _Ctx, d: _Dataset) -> str | None:
        """Why ``d`` can't be built from its dataset and file inputs as they are now, or None: an input dataset that
        is broken, or a column the recipe names that an input no longer has (after an edit or a new upload)."""
        for i, inp in enumerate(d.recipe.inputs):
            ref = inp.ref
            if isinstance(ref, DatasetRef):
                dep = ctx.datasets[ref.dataset]  # input_problem has checked it exists
                cols, label = ctx.views().get(dep.slug), dep.name
                if cols is None:
                    return f"Reads {dep.name}, which is broken."
            elif self.is_file_ref(ref):
                cols, label = ctx.file_tables().get(ref.table), ref.table
            else:
                continue  # a snapshot holds the columns it was pulled with
            missing = sorted(columns_read(d.recipe, i) - set(cols or {}))
            if cols is not None and missing:
                return f"Missing {'column' if len(missing) == 1 else 'columns'} {_and(missing)} from {label}."
        return None

    def _gc(self, ctx: _Ctx) -> None:
        """Drop unreferenced saved snapshots. Called with the workspace lock held, so ``referenced`` can't miss
        a snapshot a concurrent save just promoted. Skipped while a stored dataset can't be read."""
        if ctx.unloadable or not self.has_files():
            return
        referenced = {snapshot_key(i.ref.source, i) for d in ctx.datasets.values() for i in d.recipe.inputs
                      if isinstance(i.ref, TableRef) and not self.is_file_ref(i.ref)}
        self.snapshots.gc(referenced)

    def _set_counts(self, ctx: _Ctx) -> None:
        views = ctx.views()
        self._row_counts = {d.slug: d.meta.get("rows") for d in ctx.datasets.values() if d.slug in views}

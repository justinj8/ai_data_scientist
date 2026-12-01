"""CombineService: saved combined datasets of one workspace, as DuckDB views over files, snapshots and other views.

Order of a save: validate, guard against row explosions, promote every database input's preview copy to a saved
snapshot, ``CREATE OR REPLACE VIEW``, persist, then drop the snapshots no dataset reads any more. One lock per
workspace (this service: one per session) serializes saves, deletes, refreshes, restores and that cleanup, so the
cleanup's set of referenced snapshots is always computed after the last save finished.

A preview never creates a view. It reads the database inputs' temporary copies through the files source's own
connection (``files.fetch_df``): temporary tables belong to that connection, so the ``combined`` cursor can't see them.
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

import duckdb
from pydantic import BaseModel
from sqlglot import exp

from adsci.combine.recipe import (
    _ISO_DATE,
    DatasetRef,
    Input,
    Recipe,
    Ref,
    TableRef,
    dataset_slug,
    output_types,
    validate_recipe,
)
from adsci.combine.snapshots import (
    DEFAULT_CAP,
    SnapshotError,
    SnapshotInfo,
    SnapshotManager,
    dtype_kind,
    snapshot_key,
)
from adsci.combine.source import COMBINED_SOURCE, CombinedDataSource
from adsci.combine.sql import VIEW_SCHEMA, combine_select, input_select, key_expr, stack_conflicts
from adsci.data.files import FileDataSource
from adsci.data.identifiers import select_all_sql

if TYPE_CHECKING:
    from adsci.app.sessions import Session
    from adsci.app.store import WorkspaceStore

log = logging.getLogger(__name__)

EXPLOSION_LIMIT = 2_000_000
PREVIEW_ROWS = 50
TYPE_SAMPLE_ROWS = 500  # rows read to tell ISO date text from other text in a database's TEXT columns
DELETED_DATASET = "a deleted combined dataset"
_ERROR_CHARS = 300

DatasetStatus = Literal["ok", "partial", "broken"]


class MatchStats(BaseModel):
    """How a join's keys meet: rows on each side with a partner, and the most right rows one left key meets
    (``left_total × max_fanout`` bounds the result). All zeros for a stack."""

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


class DatasetOut(BaseModel):
    id: str
    name: str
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


def explosion_message(n: int) -> str:
    return f"This would create about {n:,} rows because keys repeat on both sides. Summarize one side first."


def _first_line(e: BaseException) -> str:
    lines = str(e).strip().splitlines()
    return (lines[0] if lines else type(e).__name__)[:_ERROR_CHARS]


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
                    return f"Missing input: {ref.table}", partial
                partial = partial or info.truncated
        return None, partial

    def status(self, d: _Dataset) -> tuple[DatasetStatus, str | None]:
        if d.id in self._status:
            return self._status[d.id]
        problem, partial = self.input_problem(d)
        if problem is None:
            if d.slug not in self.views():
                problem = self.svc.build_errors.get(d.id) or "Refresh to rebuild this dataset."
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
        probe = exp.select("*").from_(_rel(expr, "s")).limit(0)
        columns = [str(c) for c in self.session.files.fetch_df(probe.sql("duckdb")).columns]
        return _Side(expr, columns, output_types(inp, types), label, snapshot, dataset)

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

    def _match(self, recipe: Recipe, sides: list[_Side]) -> tuple[MatchStats, int, list[str]]:
        """Match stats, the exact result size (from per-key counts, without running the join) and warnings."""
        left, right = sides

        def grouped(side: _Side, alias: str, names: list[str]) -> tuple[str, str]:
            keys = [key_expr(n, alias, recipe.normalize, side.types.get(n)) for n in names]
            q = exp.select(*[exp.alias_(k, f"k{i}") for i, k in enumerate(keys)],
                           exp.alias_(exp.Count(this=exp.Star()), "n")).from_(_rel(side.expr, alias)).group_by(*[k.copy() for k in keys])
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

        warnings: list[str] = []
        if max_ln > 1:  # several left rows share one right row
            n = round(inner / rm)
            warnings.append(f"Each {right.label} matches about {n if n > 1 else max_ln:,} {left.label} rows. "
                            f"Summarize {left.label} first?")
        if max_rn > 1:  # one left row meets several right rows: left rows repeat
            n = round(inner / lm)
            warnings.append(f"Each {left.label} matches about {n if n > 1 else max_rn:,} {right.label} rows. "
                            f"Summarize {right.label} first?")
        empty = lnulls + rnulls
        if empty:
            warnings.append("1 row has an empty key and won't match." if empty == 1
                            else f"{empty:,} rows have an empty key and won't match.")
        return stats, total, warnings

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
        if check_name:
            slug = dataset_slug(recipe.name)
            for d in ctx.datasets.values():
                if d.id != self_id and d.slug == slug:
                    msgs.append(f"A combined dataset named {d.name} already exists. Pick another name.")
        return msgs

    def _col_types(self, ctx: _Ctx, recipe: Recipe) -> list[dict[str, str] | None]:
        return [ctx.catalog.columns(i.ref) for i in recipe.inputs]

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
        for inp in d.recipe.inputs:
            if isinstance(inp.ref, TableRef) and not self.is_file_ref(inp.ref) and self.has_files():
                info = self.snapshots.info(snapshot_key(inp.ref.source, inp))
                if info is not None:
                    error = self._refresh_errors.get(info.key)
                    snaps.append(info.model_copy(update={"error": error}) if error else info)
        rows = d.meta.get("rows") if status != "broken" else None
        return DatasetOut(id=d.id, name=d.name, recipe=d.recipe, status=status, problem=problem, rows=rows,
                          snapshots=snaps, updated_at=d.updated_at)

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

    def preview(self, recipe: Recipe, id: str | None = None) -> PreviewOut:  # noqa: A002 - the dataset being edited
        """Rows, size, match stats and warnings for ``recipe``, from preview snapshots; no view is created.
        ``id`` is the dataset being edited, so including itself is refused."""
        with self._lock:
            ctx = self._ctx()
            msgs = self._validate(ctx, recipe, id, check_name=False)
            if msgs:
                raise RecipeError(msgs)
            sides = self._sides(ctx, recipe, self._col_types(ctx, recipe), preview=True)
            body = self._body(recipe, sides)
            warnings = self._side_warnings(ctx, sides)
            if recipe.kind == "join":
                match, total, join_warnings = self._match(recipe, sides)
                warnings += join_warnings
                if total > EXPLOSION_LIMIT:
                    warnings.append(explosion_message(total))
            else:
                match = MatchStats()
                total = int(self.session.files.execute(f"SELECT count(*) FROM ({body.sql('duckdb')})")[0][0])
                warnings += self._stack_warnings(sides)
            df = self.session.files.fetch_df(
                exp.select("*").from_(_rel(body, "p")).limit(PREVIEW_ROWS).sql("duckdb"))
            return PreviewOut(columns=[str(c) for c in df.columns], rows=_jsonable(df), row_count=total, match=match,
                              warnings=warnings, estimated_rows=total)

    # -- public: write --------------------------------------------------------------------------------------

    def create(self, recipe: Recipe) -> DatasetOut:
        return self._save(None, recipe)

    def update(self, id: str, recipe: Recipe) -> DatasetOut:  # noqa: A002
        return self._save(id, recipe)

    def _save(self, id: str | None, recipe: Recipe) -> DatasetOut:  # noqa: A002
        with self._lock:
            ctx = self._ctx()
            old = None
            if id is not None:
                old = ctx.datasets.get(id)
                if old is None:
                    raise KeyError(id)
            msgs = self._validate(ctx, recipe, id, check_name=True)
            if msgs:
                raise RecipeError(msgs)
            col_types = self._col_types(ctx, recipe)
            if recipe.kind == "join":  # the guard runs on the preview copies, before anything is saved
                _, total, _ = self._match(recipe, self._sides(ctx, recipe, col_types, preview=True))
                if total > EXPLOSION_LIMIT:
                    raise RecipeError([explosion_message(total)])
            sides = self._sides(ctx, recipe, col_types, preview=False)  # promotes every database input to snap
            did = id or secrets.token_hex(8)
            slug = dataset_slug(recipe.name)
            self._create_view(slug, recipe, sides)
            if old is not None and old.slug != slug:
                self._drop_view(old.slug)
            rows = self._count(slug)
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

    def refresh(self, id: str | None = None) -> list[DatasetOut]:  # noqa: A002
        """Pull the database inputs of dataset ``id`` (every dataset when None) again and rebuild the views.
        A failed pull keeps the old snapshot; its error stays on the dataset until a refresh succeeds."""
        with self._lock:
            ctx = self._ctx()
            if id is not None and id not in ctx.datasets:
                raise KeyError(id)
            targets = [ctx.datasets[id]] if id is not None else list(ctx.datasets.values())
            self._db_types.clear()
            done: set[str] = set()
            for d in targets:
                col_types = self._stored_col_types(ctx, d)
                for inp, ct in zip(d.recipe.inputs, col_types, strict=True):
                    ref = inp.ref
                    if not isinstance(ref, TableRef) or self.is_file_ref(ref):
                        continue
                    key = snapshot_key(ref.source, inp)
                    if key in done:
                        continue
                    done.add(key)
                    self._refresh_one(key, ref, inp, ct)
            ctx = self._ctx()
            ids = {d.id for d in targets}
            ids |= {r.id for r in ctx.readers(ids)}
            self._rebuild(ctx, [d for d in ctx.ordered() if d.id in ids])
            ctx = self._ctx()
            self._register_source()
            self._set_counts(ctx)
            return [self._out(ctx, ctx.datasets[d.id]) for d in targets]

    def _refresh_one(self, key: str, ref: TableRef, inp: Input, col_types: dict[str, str] | None) -> None:
        src = self.session.sources.get(ref.source)
        if src is None:
            reason = self.session.unavailable.get(ref.source)
            if reason:  # removed sources simply stay broken
                self._refresh_errors[key] = reason
            return
        try:
            info = self.snapshots.refresh(key, src, inp, col_types=col_types)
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

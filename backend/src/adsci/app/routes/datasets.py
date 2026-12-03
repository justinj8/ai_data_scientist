"""Combined datasets: list, create, edit, delete, preview, match suggestions, refresh, and the data map.

Pulls from databases can take seconds, so every call into the combine service runs in a thread. Errors come back
as JSON: a recipe that can't be saved or previewed is 422 ``{"detail": [messages]}``, an unknown dataset 404, and a
snapshot or DuckDB failure 409 with a scrubbed one-line reason (never a 500 that quotes SQL).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Annotated, Any

import duckdb
from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, ValidationError

from adsci.app.public.visitor import owned_workspace
from adsci.app.routes.data import _data_changed
from adsci.app.sessions import Session, datamap_pref
from adsci.app.store import WorkspaceStore
from adsci.combine.datamap import DataMap, build_datamap
from adsci.combine.recipe import Recipe, Ref
from adsci.combine.service import BreakingEdit, CombineService, DatasetOut, PreviewOut, RecipeError
from adsci.combine.snapshots import SnapshotError
from adsci.combine.source import COMBINED_SOURCE
from adsci.combine.suggest import Suggestion, SummarizeHint, suggest

router = APIRouter(prefix="/api/workspaces/{wid}", dependencies=[Depends(owned_workspace)])

MAX_LAYOUT_CARDS = 2000
NO_DATASET = "No combined dataset with that id."
_ERROR_CHARS = 300


class DatasetsOut(BaseModel):
    datasets: list[DatasetOut]


class SuggestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    left: Ref
    right: Ref


class ColumnsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: Ref


class ColumnType(BaseModel):
    name: str
    type: str  # number | text | date | bool


class ColumnsOut(BaseModel):
    columns: list[ColumnType]


class SuggestOut(BaseModel):
    suggestions: list[Suggestion]
    summarize: SummarizeHint | None


CardKey = Annotated[str, StringConstraints(min_length=1, max_length=512)]


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    positions: Annotated[dict[CardKey, tuple[FiniteFloat, FiniteFloat]], Field(max_length=MAX_LAYOUT_CARDS)] = {}


def _messages(e: ValidationError) -> list[str]:
    """Pydantic errors as plain sentences: a recipe-level rule reads as written, a field error names its place."""
    out: list[str] = []
    for err in e.errors():
        msg = str(err["msg"]).removeprefix("Value error, ")
        loc = ".".join(str(p) for p in err["loc"])
        out.append(f"{loc}: {msg}" if loc else msg)
    return list(dict.fromkeys(out))


def _parse[T](model: type[T], body: Any) -> T:
    try:
        return model.model_validate(body)  # type: ignore[attr-defined]
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=_messages(e)) from None


async def _session(request: Request, wid: str) -> Session:
    s = await asyncio.to_thread(request.app.state.sessions.get, wid)  # 404 for an unknown workspace
    assert s.combine is not None, "SessionManager attaches the combine service when it builds a session"
    return s


def _svc(s: Session) -> CombineService:
    return s.combine


def _first_line(e: BaseException) -> str:
    lines = str(e).strip().splitlines()
    return (lines[0] if lines else type(e).__name__)[:_ERROR_CHARS]


async def _call[T](fn: Callable[..., T], *args: Any, dataset_id: str | None = None) -> T:
    """Run a combine-service call in a thread and turn its failures into clean JSON errors; a KeyError naming
    ``dataset_id`` (the dataset the call is about) is a 404."""
    try:
        return await asyncio.to_thread(fn, *args)
    except RecipeError as e:
        raise HTTPException(status_code=422, detail=e.messages) from None
    except KeyError as e:
        if dataset_id is not None and e.args[:1] == (dataset_id,):
            raise HTTPException(status_code=404, detail=NO_DATASET) from None
        # e.g. a source removed while this call ran: say what went missing, never a 500
        raise HTTPException(status_code=409, detail=f"Missing input: {_first_line(e).strip(chr(39))}") from None
    except SnapshotError as e:  # already scrubbed of the source's secrets
        raise HTTPException(status_code=409, detail=str(e)) from None
    except duckdb.Error as e:
        raise HTTPException(status_code=409, detail=f"Couldn't combine these tables: {_first_line(e)}") from None
    except ValueError as e:  # anything else the combine code rejects, as one line
        raise HTTPException(status_code=409, detail=_first_line(e)) from None


# -- datasets -----------------------------------------------------------------------------------------------------


@router.get("/datasets")
async def list_datasets(request: Request, wid: str) -> DatasetsOut:
    s = await _session(request, wid)
    return DatasetsOut(datasets=await _call(_svc(s).list))


@router.post("/datasets", status_code=201)
async def create_dataset(request: Request, wid: str, body: Annotated[Any, Body()]) -> DatasetOut:
    recipe = _parse(Recipe, body)
    s = await _session(request, wid)
    out = await _call(_svc(s).create, recipe)
    _data_changed(request, s)
    return out


@router.post("/datasets/preview")
async def preview_dataset(request: Request, wid: str, body: Annotated[Any, Body()], id: str | None = None) -> PreviewOut:  # noqa: A002
    """Rows, size, match stats and warnings for a recipe; ``id`` is the dataset being edited."""
    recipe = _parse(Recipe, body)
    s = await _session(request, wid)
    return await _call(_svc(s).preview, recipe, id)


@router.post("/datasets/suggest")
async def suggest_keys(request: Request, wid: str, body: Annotated[Any, Body()]) -> SuggestOut:
    """Ranked key pairs and a summarize-first hint for two tables, from row samples of each (ruling R11)."""
    refs = _parse(SuggestIn, body)
    s = await _session(request, wid)
    svc = _svc(s)

    def run() -> tuple[list[Suggestion], SummarizeHint | None]:
        # typed like the recipe catalog, so accepting a suggestion is never refused for a column's type
        return suggest(svc.sample(refs.left), svc.sample(refs.right),
                       svc.column_types(refs.left), svc.column_types(refs.right))

    suggestions, hint = await _call(run)
    return SuggestOut(suggestions=suggestions, summarize=hint)


@router.post("/datasets/columns")
async def column_types(request: Request, wid: str, body: Annotated[Any, Body()]) -> ColumnsOut:
    """A table's or dataset's columns typed as recipes see them (a database's ISO text dates are dates): what the
    combine UI offers filters, buckets and measures for."""
    ref = _parse(ColumnsIn, body).ref
    s = await _session(request, wid)
    types = await _call(_svc(s).column_types, ref)
    return ColumnsOut(columns=[ColumnType(name=c, type=t) for c, t in types.items()])


@router.put("/datasets/{dataset_id}", response_model=None)
async def update_dataset(request: Request, wid: str, dataset_id: str, body: Annotated[Any, Body()],
                         confirm_breaking: bool = False) -> DatasetOut | JSONResponse:
    """Save an edit. One that removes columns other datasets read answers 409 with those datasets (``breaks``) and
    the columns (``removed_columns``) unless ``confirm_breaking``; then they show as Broken."""
    recipe = _parse(Recipe, body)
    s = await _session(request, wid)
    svc = _svc(s)
    before = next((d.slug for d in await asyncio.to_thread(svc.list) if d.id == dataset_id), None)
    try:
        out = await _call(svc.update, dataset_id, recipe, confirm_breaking, dataset_id=dataset_id)
    except BreakingEdit as e:
        return JSONResponse(status_code=409, content={"detail": str(e), "breaks": e.names, "removed_columns": e.columns})
    if before and before != out.slug:
        await asyncio.to_thread(_move_card, request.app.state.store, wid, before, out.slug)
    _data_changed(request, s)
    return out


def _move_card(store: WorkspaceStore, wid: str, old_slug: str, new_slug: str) -> None:
    """A rename changes the dataset's slug, and so its map card key: its saved position moves with it."""
    layout = store.get_pref(datamap_pref(wid)) or {}
    positions = layout.get("positions") or {}
    old, new = f"{COMBINED_SOURCE}.{old_slug}", f"{COMBINED_SOURCE}.{new_slug}"
    if old in positions:
        positions[new] = positions.pop(old)
        store.set_pref(datamap_pref(wid), {**layout, "positions": positions})


@router.delete("/datasets/{dataset_id}", status_code=204)
async def delete_dataset(request: Request, wid: str, dataset_id: str) -> Response:
    s = await _session(request, wid)
    await _call(_svc(s).delete, dataset_id, dataset_id=dataset_id)
    _data_changed(request, s)
    return Response(status_code=204)


@router.post("/datasets/{dataset_id}/refresh")
async def refresh_dataset(request: Request, wid: str, dataset_id: str) -> DatasetsOut:
    """Pull the dataset's database inputs again. Returns every dataset: others reading the same snapshot change too.
    A failed pull keeps the old snapshot and shows the scrubbed reason on that snapshot's ``error``."""
    s = await _session(request, wid)
    svc = _svc(s)
    await _call(svc.refresh, dataset_id, dataset_id=dataset_id)
    _data_changed(request, s)
    return DatasetsOut(datasets=await _call(svc.list))


@router.post("/snapshots/refresh")
async def refresh_snapshots(request: Request, wid: str) -> DatasetsOut:
    s = await _session(request, wid)
    svc = _svc(s)
    await _call(svc.refresh, None)
    _data_changed(request, s)
    return DatasetsOut(datasets=await _call(svc.list))


# -- data map -------------------------------------------------------------------------------------------------------


@router.get("/datamap", response_model_by_alias=True)
async def get_datamap(request: Request, wid: str) -> DataMap:
    s = await _session(request, wid)
    store = request.app.state.store

    def build() -> DataMap:
        layout = store.get_pref(datamap_pref(wid)) or {"positions": {}}
        return build_datamap(s, store, layout)

    return await _call(build)


@router.put("/datamap/layout", status_code=204)
async def put_datamap_layout(request: Request, wid: str, body: Annotated[Any, Body()]) -> Response:
    layout = _parse(Layout, body)
    await _session(request, wid)
    store = request.app.state.store
    await asyncio.to_thread(store.set_pref, datamap_pref(wid), layout.model_dump(mode="json"))
    return Response(status_code=204)

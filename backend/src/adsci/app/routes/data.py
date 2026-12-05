"""File uploads, database connections, sample data and schema."""

from __future__ import annotations

import re
import shutil
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from adsci.app.public import limits
from adsci.app.public.connections import SAMPLE_DB, SAMPLE_DB_NAME, check_public_connection
from adsci.app.public.ratelimit import connect_limit, upload_limit
from adsci.app.public.visitor import owned_workspace
from adsci.app.sessions import FILES_SOURCE, Session
from adsci.combine.source import COMBINED_SOURCE
from adsci.data.base import LoadReport, TableInfo
from adsci.data.databases import ConnectionConfig, ConnectionFailed, SQLAlchemyDataSource
from adsci.samples import ensure_samples

router = APIRouter(prefix="/api")
ALLOWED_SUFFIXES = {".csv", ".xlsx"}
SAMPLE_SQLITE = "retail_sqlite"
RESERVED_NAMES = {FILES_SOURCE, COMBINED_SOURCE}  # the uploads and the combined datasets


def _session(request: Request, wid: str) -> Session:
    return request.app.state.sessions.get(wid)


def _data_changed(request: Request, s: Session) -> None:
    """Rebuild the briefing in the background (a no-op when the data's fingerprint is unchanged)."""
    request.app.state.briefings.schedule_soon(s)


class SourceOut(BaseModel):
    name: str
    kind: str
    dialect: str
    status: Literal["ok"] = "ok"
    tables: list[TableInfo]


class UnavailableSourceOut(BaseModel):
    """A saved database source that could not be reopened; reconnect it or remove it."""

    name: str
    kind: Literal["database"] = "database"
    status: Literal["unavailable"] = "unavailable"
    error: str
    tables: list[TableInfo] = []


class Reconnect(BaseModel):
    password: str | None = None  # omitted or null keeps the saved password
    credentials_json: str | None = None  # BigQuery; omitted or null keeps the saved key


class NewConnection(BaseModel):
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
    config: ConnectionConfig


@router.get("/workspaces/{wid}/schema", dependencies=[Depends(owned_workspace)])
def get_schema(request: Request, wid: str) -> dict[str, list[SourceOut | UnavailableSourceOut]]:
    s = _session(request, wid)
    out: list[SourceOut | UnavailableSourceOut] = []
    for name, src in s.sources.items():
        out.append(SourceOut(name=name, kind=src.kind, dialect=src.dialect, tables=src.schema()))
    for name, error in s.unavailable.items():
        out.append(UnavailableSourceOut(name=name, error=error))
    return {"sources": out}


@router.post("/workspaces/{wid}/files", dependencies=[Depends(owned_workspace), Depends(upload_limit)])
def upload_file(request: Request, wid: str, file: UploadFile = File(...)) -> dict[str, list[LoadReport]]:
    s = _session(request, wid)
    name = re.sub(r"[^\w.\- ]", "_", file.filename or "upload")
    suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(status_code=415, detail="Only .csv and .xlsx files are supported.")
    dest = s.dir / "uploads" / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    settings = request.app.state.settings
    file_cap = limits.max_upload_bytes(settings)
    mb = 1024 * 1024
    # In public mode the workspace as a whole is capped; a re-upload replaces its old copy.
    room = None
    if settings.public:
        used = limits.workspace_bytes(s.dir) - (dest.stat().st_size if dest.exists() else 0)
        room = limits.PUBLIC_WORKSPACE_BYTES - used
    written = 0
    with dest.open("wb") as out:
        while chunk := file.file.read(1024 * 1024):
            written += len(chunk)
            too_big = written > file_cap
            if too_big or (room is not None and written > room):
                out.close()
                dest.unlink(missing_ok=True)
                if too_big:
                    detail = (f"Files can be up to {file_cap // mb} MB here." if settings.public
                              else f"File is larger than {file_cap // mb} MB.")
                else:
                    detail = (f"This workspace is full ({limits.PUBLIC_WORKSPACE_BYTES // mb} MB). "
                              "Remove a file or start a new workspace.")
                raise HTTPException(status_code=413, detail=detail)
            out.write(chunk)
    try:
        reports = s.files.add_file(dest)
    except Exception as e:  # noqa: BLE001 - surface loader errors to the user
        raise HTTPException(status_code=400, detail=f"Could not read {name}: {e}") from None
    if s.combine is not None:
        s.combine.source_changed(FILES_SOURCE)  # a re-upload changes the rows (or columns) datasets read
    _data_changed(request, s)
    return {"tables": reports}


def _allowed(request: Request, cfg: ConnectionConfig) -> ConnectionConfig:
    """``cfg`` as it may be opened: on the public demo, checked and pinned (raises ConnectionFailed)."""
    settings = request.app.state.settings
    return check_public_connection(cfg, settings) if settings.public else cfg


@router.post("/connections/test", dependencies=[Depends(connect_limit)])
def test_connection(request: Request, cfg: ConnectionConfig) -> dict[str, object]:
    try:
        src = SQLAlchemyDataSource("test", _allowed(request, cfg), request.app.state.settings)
        try:
            src.test_connection()
        finally:
            src.close()
    except ConnectionFailed as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "error": None}


@router.post("/workspaces/{wid}/connections", dependencies=[Depends(owned_workspace), Depends(connect_limit)])
def add_connection(request: Request, wid: str, body: NewConnection) -> dict[str, object]:
    return _connect(request, wid, body.name, body.config)


@router.post("/workspaces/{wid}/connections/sample", dependencies=[Depends(owned_workspace)])
def add_sample_database(request: Request, wid: str) -> dict[str, object]:
    """Connect the built-in, read-only sample Postgres (the Docker image's public demo runs one)."""
    if not request.app.state.settings.demo_db:
        raise HTTPException(status_code=404, detail="There's no sample database here.")
    s = _session(request, wid)
    if SAMPLE_DB_NAME in s.sources:
        return {"name": SAMPLE_DB_NAME, "tables": s.sources[SAMPLE_DB_NAME].schema()}
    if SAMPLE_DB_NAME in s.unavailable:  # it was down when the workspace opened; try again
        s.unavailable.pop(SAMPLE_DB_NAME)
        request.app.state.store.delete_source(wid, SAMPLE_DB_NAME)
    return _connect(request, wid, SAMPLE_DB_NAME, SAMPLE_DB, unavailable="The sample database isn't running "
                    "right now. Try again in a minute, or load the sample files instead.")


def _connect(request: Request, wid: str, name: str, cfg: ConnectionConfig,
             unavailable: str | None = None) -> dict[str, object]:
    s = _session(request, wid)
    if name in RESERVED_NAMES:
        raise HTTPException(status_code=409, detail=f"'{name}' is reserved. Pick another name.")
    if name in s.sources or name in s.unavailable:
        raise HTTPException(status_code=409, detail=f"A source named '{name}' already exists.")
    try:
        src = SQLAlchemyDataSource(name, _allowed(request, cfg), s.settings)
        try:
            src.test_connection()
            tables = src.schema()
        except BaseException:
            src.close()
            raise
    except ConnectionFailed as e:
        raise HTTPException(status_code=503 if unavailable else 400, detail=unavailable or str(e)) from None
    s.sources[name] = src
    request.app.state.store.put_source(wid, name, request.app.state.sessions.storable(cfg))
    if s.combine is not None:
        s.combine.source_changed(name)  # datasets left Broken when a source of this name was removed come back
    _data_changed(request, s)
    return {"name": name, "tables": tables}


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


@router.delete("/workspaces/{wid}/sources/{name}", status_code=204, dependencies=[Depends(owned_workspace)])
def delete_source(request: Request, wid: str, name: str, force: bool = False) -> Response:
    """Remove a source. When combined datasets read it, answer 409 with their names unless ``force``; with
    ``force`` they stay, shown as broken ("Missing input: ..."), never deleted silently."""
    s = _session(request, wid)
    if name == COMBINED_SOURCE:
        raise HTTPException(status_code=409, detail="Combined datasets are removed one at a time, not as a source.")
    if name not in s.sources and name not in s.unavailable:
        raise HTTPException(status_code=404, detail=f"No source named '{name}'.")
    if name == FILES_SOURCE and s.combine is not None:
        # Every combined dataset (its view and snapshots) lives in the uploads' DuckDB, so closing it would pull
        # the ground from under all of them, whatever they read: they have to go first.
        every = [d.name for d in s.combine.list()]
        if every:
            return JSONResponse(status_code=409, content={
                "detail": f"Used by {_and(every)}. Delete those combined datasets first.", "used_by": every})
    used = s.combine.used_by(name) if s.combine is not None else []
    if used and not force:
        return JSONResponse(status_code=409, content={"detail": f"Used by {_and(used)}.", "used_by": used})
    src = s.sources.pop(name, None)
    s.unavailable.pop(name, None)
    if src is not None:
        src.close()
    if name == FILES_SOURCE and (views := s.sources.pop(COMBINED_SOURCE, None)) is not None:
        views.close()  # it reads through the connection just closed; the next saved dataset registers it again
    request.app.state.store.delete_source(wid, name)
    if s.combine is not None:
        s.combine.mark_broken_for(name)  # recomputed under the workspace lock: a dataset saved meanwhile counts
    _data_changed(request, s)
    return Response(status_code=204)


@router.post("/workspaces/{wid}/sources/{name}/reconnect", dependencies=[Depends(owned_workspace), Depends(connect_limit)])
def reconnect_source(request: Request, wid: str, name: str, body: Reconnect | None = None) -> dict[str, object]:
    s = _session(request, wid)
    body = body or Reconnect()
    try:
        src = request.app.state.sessions.reconnect(s, name, body.password, body.credentials_json)
        tables = src.schema()
    except ConnectionFailed as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if s.combine is not None:
        s.combine.source_changed(name)
    _data_changed(request, s)
    return {"name": name, "tables": tables}


@router.post("/workspaces/{wid}/sources/{name}/refresh", dependencies=[Depends(owned_workspace)])
def refresh_source(request: Request, wid: str, name: str) -> dict[str, object]:
    """Read a source's tables and row counts again (database schemas are cached until this is called)."""
    s = _session(request, wid)
    if name in s.unavailable:
        raise HTTPException(status_code=409, detail=f"'{name}' is unavailable. Reconnect it, then refresh.")
    src = s.sources.get(name)
    if src is None:
        raise HTTPException(status_code=404, detail=f"No source named '{name}'.")
    try:
        tables = src.schema(refresh=True) if isinstance(src, SQLAlchemyDataSource) else src.schema()
    except Exception as e:  # noqa: BLE001 - a dropped connection must reach the user, scrubbed
        raise HTTPException(status_code=400, detail=f"Could not refresh '{name}'. Check the connection and try "
                                                    f"again, or reconnect it. ({type(e).__name__})") from None
    if s.combine is not None:
        s.combine.source_changed(name)
    _data_changed(request, s)
    return {"name": name, "tables": tables}


@router.post("/workspaces/{wid}/samples/{dataset}", dependencies=[Depends(owned_workspace)])
def load_sample(request: Request, wid: str, dataset: str) -> dict[str, object]:
    if dataset != "retail":
        raise HTTPException(status_code=404, detail="Unknown sample dataset. Available: retail.")
    s = _session(request, wid)
    sample_dir = ensure_samples(s.settings)
    existing = {t.name for t in s.files.schema()} if FILES_SOURCE in s.sources else set()
    for fname in ("orders.csv", "customers.csv", "experiment.csv"):
        if fname.removesuffix(".csv") not in existing:
            s.files.add_file(sample_dir / fname)
    if SAMPLE_SQLITE not in s.sources:
        db_copy = s.dir / "retail.db"
        shutil.copy(sample_dir / "retail.db", db_copy)
        cfg = ConnectionConfig(engine="sqlite", database=str(db_copy))
        s.sources[SAMPLE_SQLITE] = SQLAlchemyDataSource(SAMPLE_SQLITE, cfg, s.settings)
        s.unavailable.pop(SAMPLE_SQLITE, None)
        request.app.state.store.put_source(wid, SAMPLE_SQLITE, cfg)
    if s.combine is not None:
        for name in (FILES_SOURCE, SAMPLE_SQLITE):
            s.combine.source_changed(name)
    _data_changed(request, s)
    return {"sources": [FILES_SOURCE, SAMPLE_SQLITE]}

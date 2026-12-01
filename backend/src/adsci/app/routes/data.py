"""File uploads, database connections, sample data and schema."""

from __future__ import annotations

import re
import shutil
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field

from adsci.app.sessions import FILES_SOURCE, Session
from adsci.data.base import LoadReport, TableInfo
from adsci.data.databases import ConnectionConfig, ConnectionFailed, SQLAlchemyDataSource
from adsci.samples import ensure_samples

router = APIRouter(prefix="/api")
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
ALLOWED_SUFFIXES = {".csv", ".xlsx"}
SAMPLE_SQLITE = "retail_sqlite"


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


class NewConnection(BaseModel):
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
    config: ConnectionConfig


@router.get("/workspaces/{wid}/schema")
def get_schema(request: Request, wid: str) -> dict[str, list[SourceOut | UnavailableSourceOut]]:
    s = _session(request, wid)
    out: list[SourceOut | UnavailableSourceOut] = []
    for name, src in s.sources.items():
        out.append(SourceOut(name=name, kind=src.kind, dialect=src.dialect, tables=src.schema()))
    for name, error in s.unavailable.items():
        out.append(UnavailableSourceOut(name=name, error=error))
    return {"sources": out}


@router.post("/workspaces/{wid}/files")
def upload_file(request: Request, wid: str, file: UploadFile = File(...)) -> dict[str, list[LoadReport]]:
    s = _session(request, wid)
    name = re.sub(r"[^\w.\- ]", "_", file.filename or "upload")
    suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(status_code=415, detail="Only .csv and .xlsx files are supported.")
    dest = s.dir / "uploads" / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with dest.open("wb") as out:
        while chunk := file.file.read(1024 * 1024):
            written += len(chunk)
            if written > MAX_UPLOAD_BYTES:
                out.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="File is larger than 200 MB.")
            out.write(chunk)
    try:
        reports = s.files.add_file(dest)
    except Exception as e:  # noqa: BLE001 - surface loader errors to the user
        raise HTTPException(status_code=400, detail=f"Could not read {name}: {e}") from None
    _data_changed(request, s)
    return {"tables": reports}


@router.post("/connections/test")
def test_connection(request: Request, cfg: ConnectionConfig) -> dict[str, object]:
    try:
        src = SQLAlchemyDataSource("test", cfg, request.app.state.settings)
        try:
            src.test_connection()
        finally:
            src.close()
    except ConnectionFailed as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "error": None}


@router.post("/workspaces/{wid}/connections")
def add_connection(request: Request, wid: str, body: NewConnection) -> dict[str, object]:
    s = _session(request, wid)
    if body.name in s.sources or body.name in s.unavailable:
        raise HTTPException(status_code=409, detail=f"A source named '{body.name}' already exists.")
    try:
        src = SQLAlchemyDataSource(body.name, body.config, s.settings)
        src.test_connection()
        tables = src.schema()
    except ConnectionFailed as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    s.sources[body.name] = src
    request.app.state.store.put_source(wid, body.name, body.config)
    _data_changed(request, s)
    return {"name": body.name, "tables": tables}


@router.delete("/workspaces/{wid}/sources/{name}", status_code=204)
def delete_source(request: Request, wid: str, name: str) -> Response:
    s = _session(request, wid)
    src = s.sources.pop(name, None)
    if src is None and s.unavailable.pop(name, None) is None:
        raise HTTPException(status_code=404, detail=f"No source named '{name}'.")
    if src is not None:
        src.close()
    request.app.state.store.delete_source(wid, name)
    _data_changed(request, s)
    return Response(status_code=204)


@router.post("/workspaces/{wid}/sources/{name}/reconnect")
def reconnect_source(request: Request, wid: str, name: str, body: Reconnect | None = None) -> dict[str, object]:
    s = _session(request, wid)
    try:
        src = request.app.state.sessions.reconnect(s, name, (body or Reconnect()).password)
        tables = src.schema()
    except ConnectionFailed as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    _data_changed(request, s)
    return {"name": name, "tables": tables}


@router.post("/workspaces/{wid}/sources/{name}/refresh")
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
    _data_changed(request, s)
    return {"name": name, "tables": tables}


@router.post("/workspaces/{wid}/samples/{dataset}")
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
    _data_changed(request, s)
    return {"sources": [FILES_SOURCE, SAMPLE_SQLITE]}

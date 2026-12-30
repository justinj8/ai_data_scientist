"""Dataset overview, the insights board, question history and exports."""

from __future__ import annotations

import asyncio
import secrets
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlglot import exp

from adsci.app.overview import build_overview
from adsci.app.public import limits
from adsci.app.public.visitor import owned_workspace
from adsci.exports.report import build_html_report, build_report
from adsci.tools.base import UIBlock

router = APIRouter(prefix="/api")
OVERVIEW_ROWS = 200_000


class Insight(BaseModel):
    id: str = Field(default_factory=lambda: secrets.token_hex(6))
    question_id: str | None = None
    title: str
    block: UIBlock
    note: str | None = None
    order: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class NewInsight(BaseModel):
    question_id: str | None = None
    title: str = Field(min_length=1, max_length=200)
    block: UIBlock
    note: str | None = None


class InsightOrder(BaseModel):
    ids: list[str]


class InsightPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    note: str | None = None
    order: int | None = Field(None, ge=0)


def _session(request: Request, wid: str):
    return request.app.state.sessions.get(wid)


def _save(request: Request, s) -> None:
    request.app.state.sessions.save_insights(s)


def _check_room(request: Request, s, growth: int) -> None:
    """Public mode: pinned charts live in the shared store, so they count toward the workspace's cap."""
    if growth > 0 and request.app.state.settings.public:
        if limits.used_bytes(s) + growth > limits.PUBLIC_WORKSPACE_BYTES:
            raise HTTPException(status_code=413, detail=limits.FULL.format(mb=limits.PUBLIC_WORKSPACE_BYTES >> 20))


@router.get("/workspaces/{wid}/overview", dependencies=[Depends(owned_workspace)])
async def overview(request: Request, wid: str, source: str, table: str) -> dict:
    s = await asyncio.to_thread(_session, request, wid)
    try:
        src = s.get_source(source)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e.args[0])) from None
    if table not in {t.name for t in src.schema()}:
        raise HTTPException(status_code=404, detail=f"No table '{table}' in source '{source}'.")
    sql = exp.select("*").from_(exp.to_table(table, dialect=src.dialect)).sql(dialect=src.dialect)
    df = await asyncio.to_thread(src.query, sql, OVERVIEW_ROWS)
    out = await asyncio.to_thread(build_overview, df)
    out["sampled"] = len(df) >= OVERVIEW_ROWS
    return out


@router.get("/workspaces/{wid}/insights", dependencies=[Depends(owned_workspace)])
def list_insights(request: Request, wid: str) -> dict:
    s = _session(request, wid)
    return {"insights": [i.model_dump(mode="json") for i in sorted(s.insights, key=lambda i: i.order)]}


@router.post("/workspaces/{wid}/insights", dependencies=[Depends(owned_workspace)])
def add_insight(request: Request, wid: str, body: NewInsight) -> dict:
    s = _session(request, wid)
    ins = Insight(**body.model_dump(), order=len(s.insights))
    _check_room(request, s, len(ins.model_dump_json()))
    s.insights.append(ins)
    _save(request, s)
    return ins.model_dump(mode="json")


@router.put("/workspaces/{wid}/insights/order", status_code=204, dependencies=[Depends(owned_workspace)])
def reorder_insights(request: Request, wid: str, body: InsightOrder) -> Response:
    s = _session(request, wid)
    by_id = {i.id: i for i in s.insights}
    if len(body.ids) != len(by_id) or set(body.ids) != set(by_id):
        raise HTTPException(status_code=422, detail="ids must list every insight on the board exactly once.")
    for n, iid in enumerate(body.ids):
        by_id[iid].order = n
    _save(request, s)
    return Response(status_code=204)


@router.patch("/workspaces/{wid}/insights/{iid}", dependencies=[Depends(owned_workspace)])
def patch_insight(request: Request, wid: str, iid: str, body: InsightPatch) -> dict:
    s = _session(request, wid)
    items = sorted(s.insights, key=lambda i: i.order)
    ins = next((i for i in items if i.id == iid), None)
    if ins is None:
        raise HTTPException(status_code=404, detail="Insight not found.")
    if body.title is not None:
        ins.title = body.title
    if body.note is not None:
        _check_room(request, s, len(body.note) - len(ins.note or ""))
        ins.note = body.note
    if body.order is not None:
        items.remove(ins)
        items.insert(min(body.order, len(items)), ins)
        for n, i in enumerate(items):
            i.order = n
    _save(request, s)
    return ins.model_dump(mode="json")


@router.delete("/workspaces/{wid}/insights/{iid}", status_code=204, dependencies=[Depends(owned_workspace)])
def delete_insight(request: Request, wid: str, iid: str) -> Response:
    s = _session(request, wid)
    before = len(s.insights)
    s.insights = [i for i in s.insights if i.id != iid]
    if len(s.insights) == before:
        raise HTTPException(status_code=404, detail="Insight not found.")
    for n, i in enumerate(sorted(s.insights, key=lambda i: i.order)):
        i.order = n
    _save(request, s)
    return Response(status_code=204)


@router.get("/workspaces/{wid}/questions", dependencies=[Depends(owned_workspace)])
def questions(request: Request, wid: str) -> dict:
    # ``busy``: a question is still being answered. After its stream dropped, Ask polls this until the answer is
    # saved (then shows it) or the workspace is free again (then says the connection was lost).
    s = _session(request, wid)
    return {"questions": [q.model_dump(mode="json") for q in s.questions], "busy": s.lock.locked()}


@router.get("/workspaces/{wid}/export/notebook", dependencies=[Depends(owned_workspace)])
def export_notebook(request: Request, wid: str, portable: bool = False) -> Response:
    # Imported here: it pulls in jupyter_client and nbformat, which app startup must not wait for.
    from adsci.exports.notebook import build_notebook

    s = _session(request, wid)
    return Response(build_notebook(s, portable=portable), media_type="application/x-ipynb+json",
                    headers={"Content-Disposition": 'attachment; filename="ai-data-scientist-analysis.ipynb"'})


@router.get("/workspaces/{wid}/export/report", dependencies=[Depends(owned_workspace)])
def export_report(request: Request, wid: str) -> Response:
    return Response(build_report(_session(request, wid)), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="ai-data-scientist-report.md"'})


@router.get("/workspaces/{wid}/export/report.html", dependencies=[Depends(owned_workspace)])
def export_report_html(request: Request, wid: str) -> Response:
    return Response(build_html_report(_session(request, wid)), media_type="text/html; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="ai-data-scientist-report.html"'})

"""Business context: the user's description of the business, rules, metric definitions, column notes and
verified answers."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlglot import exp

from adsci.app.public.visitor import owned_workspace
from adsci.context.draft import draft_descriptions
from adsci.context.models import MAX_VERIFIED, ContextEdit, VerifiedAnswer, VerifiedQuery, WorkspaceContext

router = APIRouter(prefix="/api")
DRAFT_ROWS = 50_000


class VerifyBody(BaseModel):
    question_id: str = Field(min_length=1, max_length=40)


class DraftBody(BaseModel):
    source: str = Field(min_length=1, max_length=200)
    table: str = Field(min_length=1, max_length=300)


def _session(request: Request, wid: str):
    return request.app.state.sessions.get(wid)


async def _save(request: Request, s, ctx: WorkspaceContext) -> WorkspaceContext:
    ctx = ctx.model_copy(update={"updated_at": datetime.now(UTC)})
    await asyncio.to_thread(request.app.state.sessions.save_context, s, ctx)
    return ctx


@router.get("/workspaces/{wid}/context", dependencies=[Depends(owned_workspace)])
async def get_context(request: Request, wid: str) -> WorkspaceContext:
    s = await asyncio.to_thread(_session, request, wid)
    return s.context


@router.put("/workspaces/{wid}/context", dependencies=[Depends(owned_workspace)])
async def put_context(request: Request, wid: str, body: ContextEdit) -> WorkspaceContext:
    """Replace the edited parts; verified answers stay as they are."""
    s = await asyncio.to_thread(_session, request, wid)
    ctx = WorkspaceContext(**body.model_dump(), verified=s.context.verified)
    return await _save(request, s, ctx)


def verified_from(record) -> VerifiedAnswer:
    """A verified answer from a finished question: its text and the steps' SQL and Python that worked."""
    queries = [
        VerifiedQuery(source=st.source, sql=st.code, language="python" if st.language == "python" else "sql")
        for st in record.steps
        if st.code and not st.is_error and st.language in ("sql", "python")
    ][:20]
    return VerifiedAnswer(question=record.question[:8000], answer=record.answer[:20_000], queries=queries,
                          question_id=record.id, model_id=record.model_id)


@router.post("/workspaces/{wid}/context/verified", dependencies=[Depends(owned_workspace)])
async def add_verified(request: Request, wid: str, body: VerifyBody) -> WorkspaceContext:
    s = await asyncio.to_thread(_session, request, wid)
    if any(v.question_id == body.question_id for v in s.context.verified):
        return s.context  # already verified: saving twice changes nothing
    record = next((q for q in s.questions if q.id == body.question_id), None)
    if record is None:
        raise HTTPException(status_code=404, detail="That answer isn't in this workspace any more.")
    if not record.answer.strip():
        raise HTTPException(status_code=422, detail="That question has no finished answer to verify.")
    verified = [*s.context.verified, verified_from(record)][-MAX_VERIFIED:]
    return await _save(request, s, s.context.model_copy(update={"verified": verified}))


@router.delete("/workspaces/{wid}/context/verified/{vid}", dependencies=[Depends(owned_workspace)])
async def remove_verified(request: Request, wid: str, vid: str) -> WorkspaceContext:
    s = await asyncio.to_thread(_session, request, wid)
    kept = [v for v in s.context.verified if v.id != vid]
    if len(kept) == len(s.context.verified):
        raise HTTPException(status_code=404, detail="No such verified answer.")
    return await _save(request, s, s.context.model_copy(update={"verified": kept}))


@router.post("/workspaces/{wid}/context/draft", dependencies=[Depends(owned_workspace)])
async def draft(request: Request, wid: str, body: DraftBody) -> dict:
    """Data-derived descriptions of a table's columns (type, range, common values), for the user to edit."""
    s = await asyncio.to_thread(_session, request, wid)
    try:
        src = s.get_source(body.source)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e.args[0])) from None
    tables = await asyncio.to_thread(src.schema)
    if body.table not in {t.name for t in tables}:
        raise HTTPException(status_code=404, detail=f"No table '{body.table}' in source '{body.source}'.")
    sql = exp.select("*").from_(exp.to_table(body.table, dialect=src.dialect)).sql(dialect=src.dialect)
    df = await asyncio.to_thread(src.query, sql, DRAFT_ROWS)
    columns = await asyncio.to_thread(draft_descriptions, df)
    return {"source": body.source, "table": body.table, "columns": columns, "sampled": len(df) >= DRAFT_ROWS}

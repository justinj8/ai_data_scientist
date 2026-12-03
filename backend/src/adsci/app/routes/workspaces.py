"""Workspaces: list, create, rename, duplicate and delete."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, StringConstraints

from adsci.app.public.visitor import owned_workspace, visitor_id
from adsci.app.sessions import DEFAULT_NAME, MAX_NAME, SessionManager
from adsci.app.store import WorkspaceRow

router = APIRouter(prefix="/api/workspaces")

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME)]


class WorkspaceOut(BaseModel):
    id: str
    name: str
    created_at: datetime
    updated_at: datetime
    model_key: str | None = None

    @classmethod
    def of(cls, row: WorkspaceRow) -> WorkspaceOut:
        return cls(**row.model_dump())


class NewWorkspace(BaseModel):
    name: Name = DEFAULT_NAME


class WorkspacePatch(BaseModel):
    name: Name | None = None
    model_key: str | None = None  # omitted or null leaves it unchanged


def _sessions(request: Request) -> SessionManager:
    return request.app.state.sessions


@router.get("")
async def list_workspaces(request: Request) -> dict[str, list[WorkspaceOut]]:
    rows = await asyncio.to_thread(_sessions(request).ensure_default, visitor_id(request))
    return {"workspaces": [WorkspaceOut.of(r) for r in rows]}


@router.post("")
async def create_workspace(request: Request, body: NewWorkspace | None = None) -> WorkspaceOut:
    sessions = _sessions(request)
    s = await asyncio.to_thread(sessions.create, (body or NewWorkspace()).name, visitor_id(request))
    return WorkspaceOut.of(sessions.row(s.id))


@router.patch("/{wid}", dependencies=[Depends(owned_workspace)])
async def patch_workspace(request: Request, wid: str, body: WorkspacePatch) -> WorkspaceOut:
    sessions = _sessions(request)

    def apply() -> WorkspaceRow:
        row = sessions.row(wid)
        if body.name is not None:
            row = sessions.rename(wid, body.name)
        if body.model_key is not None:
            row = sessions.set_model(wid, body.model_key)
        return row

    return WorkspaceOut.of(await asyncio.to_thread(apply))


@router.post("/{wid}/duplicate", dependencies=[Depends(owned_workspace)])
async def duplicate_workspace(request: Request, wid: str) -> WorkspaceOut:
    sessions = _sessions(request)
    s = await asyncio.to_thread(sessions.duplicate, wid)
    return WorkspaceOut.of(sessions.row(s.id))


@router.delete("/{wid}", status_code=204, dependencies=[Depends(owned_workspace)])
async def delete_workspace(request: Request, wid: str) -> Response:
    request.app.state.briefings.cancel(wid)
    await asyncio.to_thread(_sessions(request).delete, wid)
    return Response(status_code=204)

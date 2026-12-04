"""Workspaces: list, create, rename, duplicate and delete."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, StringConstraints

from adsci.app.public import limits
from adsci.app.public.ratelimit import create_limit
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


def _check_room(request: Request) -> None:
    """Public mode: a visitor holds at most MAX_WORKSPACES."""
    vid = visitor_id(request)
    if vid is not None and request.app.state.store.count_owned(vid) >= limits.MAX_WORKSPACES:
        raise HTTPException(
            status_code=429,
            detail=f"You can have up to {limits.MAX_WORKSPACES} workspaces. Delete one to make another.",
        )


@router.get("")
async def list_workspaces(request: Request) -> dict[str, list[WorkspaceOut]]:
    vid = visitor_id(request)
    if vid is None and request.app.state.settings.public:
        raise HTTPException(status_code=404, detail="Not found.")  # never list every visitor's workspaces
    # A visitor with no workspace is about to get a default one: that counts as a new workspace for its IP,
    # since a client that drops its cookie is a new visitor every time.
    if vid is not None and request.app.state.store.count_owned(vid) == 0:
        create_limit.hit_ip(request)
    rows = await asyncio.to_thread(_sessions(request).ensure_default, vid)
    return {"workspaces": [WorkspaceOut.of(r) for r in rows]}


@router.post("", dependencies=[Depends(create_limit)])
async def create_workspace(request: Request, body: NewWorkspace | None = None) -> WorkspaceOut:
    _check_room(request)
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


@router.post("/{wid}/duplicate", dependencies=[Depends(owned_workspace), Depends(create_limit)])
async def duplicate_workspace(request: Request, wid: str) -> WorkspaceOut:
    _check_room(request)
    sessions = _sessions(request)
    s = await asyncio.to_thread(sessions.duplicate, wid)
    return WorkspaceOut.of(sessions.row(s.id))


@router.delete("/{wid}", status_code=204, dependencies=[Depends(owned_workspace)])
async def delete_workspace(request: Request, wid: str) -> Response:
    request.app.state.briefings.cancel(wid)
    await asyncio.to_thread(_sessions(request).delete, wid)
    return Response(status_code=204)

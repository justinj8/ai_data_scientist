"""The workspace briefing: its status (building it when the data changed) and a manual regenerate."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Request, Response

from adsci.app.public.visitor import owned_workspace
from adsci.app.sessions import Session
from adsci.briefing.models import BriefingStatus
from adsci.briefing.runner import BriefingRunner

router = APIRouter(prefix="/api/workspaces", dependencies=[Depends(owned_workspace)])


def _runner(request: Request) -> BriefingRunner:
    return request.app.state.briefings


async def _session(request: Request, wid: str) -> Session:
    return await asyncio.to_thread(request.app.state.sessions.get, wid)  # 404 for an unknown workspace


@router.get("/{wid}/briefing")
async def get_briefing(request: Request, wid: str) -> BriefingStatus:
    s = await _session(request, wid)
    runner = _runner(request)
    await runner.schedule(s)  # a no-op unless there is data and the stored briefing is stale or missing
    return await asyncio.to_thread(runner.status, s)


@router.post("/{wid}/briefing/regenerate", status_code=202)
async def regenerate_briefing(request: Request, wid: str) -> Response:
    s = await _session(request, wid)
    await _runner(request).schedule(s, force=True)
    return Response(status_code=202)

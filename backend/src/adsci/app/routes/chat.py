"""Ask a question: the agent's work streams back as Server-Sent Events."""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints
from sse_starlette.sse import EventSourceResponse
from starlette.background import BackgroundTask

from adsci.agent.events import DoneEvent, ErrorEvent
from adsci.app.public.keys import key_from_headers, resolve_model, scrub
from adsci.app.public.ratelimit import ask_limit
from adsci.app.public.visitor import owned_workspace
from adsci.llm.base import ProviderError

router = APIRouter(prefix="/api")
log = logging.getLogger(__name__)
NOT_SAVED = "Your answer is shown but couldn't be saved. Ask again to keep it in this workspace."


class AskBody(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
    model: str | None = None  # "opus" | "sonnet" | "gpt" | "grok" | a model id; default: opus
    # "investigate": scope the change, test several hypotheses in parallel and write a ranked, cited report.
    mode: Literal["ask", "investigate"] = "ask"


@router.post("/workspaces/{wid}/ask", dependencies=[Depends(owned_workspace), Depends(ask_limit)])
async def ask(request: Request, wid: str, body: AskBody) -> EventSourceResponse:
    public = request.app.state.settings.public
    # Public mode runs on the visitor's own key. Only the adapter and the key (for scrubbing) leave this block.
    key = ""
    provider = ""
    adapter = None
    early: ErrorEvent | None = None
    if public:
        try:
            provider, key = key_from_headers(request)
            adapter = request.app.state.adapters.for_api_key(provider, key)
        except ProviderError as e:
            early = ErrorEvent(message=scrub(e.message, key), user_action=e.user_action)
    sessions = request.app.state.sessions
    session = await asyncio.to_thread(sessions.get, wid)
    # No await between the check and the take: acquire() on a free asyncio.Lock never yields, so a second
    # ask can never slip in between them.
    if session.lock.locked():
        raise HTTPException(status_code=409, detail="This workspace is already answering a question.")
    await session.lock.acquire()
    released = False

    def release() -> None:
        nonlocal released
        if not released:
            released = True
            session.lock.release()

    orchestrator = request.app.state.orchestrator

    def out(event):
        if isinstance(event, ErrorEvent) and key:
            event = event.model_copy(update={"message": scrub(event.message, key)})
        return {"event": event.type, "data": event.model_dump_json()}

    async def events():
        nonlocal adapter
        try:
            if early is not None:
                yield out(early)
                return
            try:
                if public:
                    model = await resolve_model(adapter, provider, body.model)
                else:
                    adapter, model = await request.app.state.models.resolve(body.model)
            except ProviderError as e:
                yield out(ErrorEvent(message=e.message, user_action=e.user_action))
                return
            except Exception as e:  # noqa: BLE001 - always end the stream with an event the UI understands
                yield out(ErrorEvent(message=f"Could not start the model: {e}", user_action="retry"))
                return
            runner = orchestrator.investigate if body.mode == "investigate" else orchestrator.run
            async for event in runner(session, body.question, adapter, model):
                if isinstance(event, DoneEvent):
                    # Saved before the client hears "done", so a finished question is never lost.
                    try:
                        await asyncio.to_thread(sessions.save_question, session, session.questions[-1])
                    except Exception:  # noqa: BLE001 - the stream must still end with an event the UI understands
                        log.exception("Workspace %s: could not save question %s", wid, event.question_id)
                        yield out(ErrorEvent(message=NOT_SAVED, user_action="retry"))
                        return
                yield out(event)
        finally:
            release()

    try:
        # The background task frees the lock when the stream never started (the client left early).
        return EventSourceResponse(events(), ping=15, background=BackgroundTask(release))
    except BaseException:
        release()
        raise

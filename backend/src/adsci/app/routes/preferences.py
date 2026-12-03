"""App-wide preferences."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, StrictBool

from adsci.app.public.guards import local_only
from adsci.briefing.runner import PREF_AI_BRIEFING

router = APIRouter(prefix="/api/preferences")


class Preferences(BaseModel):
    ai_briefing: bool


class PreferencesPatch(BaseModel):
    ai_briefing: StrictBool = True  # omitted leaves it unchanged; null is rejected


def _read(store) -> Preferences:
    return Preferences(ai_briefing=bool(store.get_pref(PREF_AI_BRIEFING, True)))


@router.get("")
async def get_preferences(request: Request) -> Preferences:
    if request.app.state.settings.public:
        return Preferences(ai_briefing=False)  # a public server never calls a model
    return await asyncio.to_thread(_read, request.app.state.store)


@router.patch("", dependencies=[Depends(local_only)])
async def patch_preferences(request: Request, body: PreferencesPatch) -> Preferences:
    store = request.app.state.store

    def apply() -> Preferences:
        if "ai_briefing" in body.model_fields_set:
            store.set_pref(PREF_AI_BRIEFING, body.ai_briefing)
        return _read(store)

    return await asyncio.to_thread(apply)

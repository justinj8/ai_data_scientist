"""Routes that exist only in public mode."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from adsci.app.public.guards import public_only
from adsci.app.public.keys import key_from_headers, provider_choices, scrub
from adsci.app.public.ratelimit import ask_limit
from adsci.llm.base import ProviderError
from adsci.llm.registry import ModelChoice

router = APIRouter(prefix="/api/public", dependencies=[Depends(public_only)])


# Shares the ask limit: otherwise this would be an unlimited way to test stolen keys through our IP.
@router.post("/check-key", dependencies=[Depends(ask_limit)])
async def check_key(request: Request) -> dict[str, list[ModelChoice]]:
    """Checks the visitor's key by listing models with it; the key is never kept."""
    try:
        provider, key = key_from_headers(request)
    except ProviderError as e:
        raise HTTPException(status_code=400, detail=e.message) from None
    try:
        listed = await request.app.state.adapters.for_api_key(provider, key).list_models()
    except ProviderError as e:
        raise HTTPException(status_code=400, detail=scrub(e.message, key)) from None
    except Exception:  # noqa: BLE001 - the error text may echo the key, so say nothing of it
        raise HTTPException(status_code=400, detail="Couldn't check that key. Try again.") from None
    return {"models": provider_choices(provider, listed)}

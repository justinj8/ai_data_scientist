"""Route guard that switches a feature off in public mode."""

from __future__ import annotations

from fastapi import HTTPException, Request


def local_only(request: Request) -> None:
    """Dependency: answers 404 when the server runs in public mode."""
    if request.app.state.settings.public:
        raise HTTPException(status_code=404, detail="Not found.")


def public_only(request: Request) -> None:
    """Dependency: answers 404 when the server runs locally."""
    if not request.app.state.settings.public:
        raise HTTPException(status_code=404, detail="Not found.")

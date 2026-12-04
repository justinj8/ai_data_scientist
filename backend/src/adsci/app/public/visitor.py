"""Visitor identity for the public demo: a signed cookie, and a dependency that hides other visitors' workspaces."""

from __future__ import annotations

import secrets
import threading
import time

from fastapi import HTTPException, Request
from itsdangerous import BadSignature, URLSafeSerializer
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

VISITOR_COOKIE = "adsci_visitor"
COOKIE_MAX_AGE_S = 30 * 24 * 3600
# The kernel's token-protected bridge and the health check have no visitor.
TOUCH_INTERVAL_S = 600
_clock = time.monotonic
_touched: dict[str, float] = {}
_touch_lock = threading.Lock()
_UNGATED_PREFIXES = ("/internal/", "/api/health")


class VisitorMiddleware:
    """Reads the signed visitor cookie, or mints a new id and sets the cookie; the id lands in scope state."""

    def __init__(self, app: ASGIApp, secret: bytes, secure: bool = True):
        self.app = app
        self._signer = URLSafeSerializer(secret, salt="visitor")
        self._secure = secure

    def _read(self, scope: Scope) -> str | None:
        for name, value in scope["headers"]:
            if name == b"cookie":
                raw = cookie_parser(value.decode("latin-1")).get(VISITOR_COOKIE)
                if raw:
                    try:
                        vid = self._signer.loads(raw)
                    except BadSignature:
                        return None
                    return vid if isinstance(vid, str) and vid else None
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or scope["path"].startswith(_UNGATED_PREFIXES):
            await self.app(scope, receive, send)
            return
        vid = self._read(scope)
        fresh = vid is None
        if fresh:
            vid = secrets.token_hex(16)
        scope.setdefault("state", {})["visitor"] = vid
        if not fresh or scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cookie = (f"{VISITOR_COOKIE}={self._signer.dumps(vid)}; Max-Age={COOKIE_MAX_AGE_S}; Path=/; "
                  f"HttpOnly; SameSite=Lax" + ("; Secure" if self._secure else ""))

        async def send_with_cookie(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).append((b"set-cookie", cookie.encode("latin-1")))
            await send(message)

        await self.app(scope, receive, send_with_cookie)


def visitor_id(request: Request) -> str | None:
    """The visitor's id; None in local mode, where there is no middleware."""
    return getattr(request.state, "visitor", None)


def owned_workspace(request: Request, wid: str) -> None:
    """Dependency: another visitor's workspace answers 404, as if it did not exist. No-op in local mode."""
    if not request.app.state.settings.public:
        return
    row = request.app.state.store.get(wid)
    vid = visitor_id(request)
    if row is None or vid is None or row.owner != vid:
        raise HTTPException(status_code=404, detail="Workspace not found.")

    _record_activity(request.app.state.store, wid)


def _record_activity(store, wid: str) -> None:
    """Mark the workspace as in use, at most once per TOUCH_INTERVAL_S, so the idle sweep spares it."""
    now = _clock()
    with _touch_lock:
        last = _touched.get(wid)
        if last is not None and now - last < TOUCH_INTERVAL_S:
            return
        if len(_touched) > 1000:  # drop stale entries
            for k in [k for k, t in _touched.items() if now - t >= TOUCH_INTERVAL_S]:
                del _touched[k]
        _touched[wid] = now
    store.touch(wid)

"""Public mode: refuse oversized request bodies before anything reads them.

FastAPI reads and parses the whole body (an upload lands in a temp file) before a route's dependencies run, so
without this the ownership check, the rate limit and the upload cap all come after the bytes are on disk.
"""

from __future__ import annotations

import re

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MB = 1024 * 1024
DEFAULT_LIMIT = 1 * MB
MULTIPART_OVERHEAD = 1 * MB  # room for the form's boundaries and headers around the file
INSIGHT_LIMIT = 10 * MB  # a pinned chart carries its whole figure, which passes 1 MB for charts over many rows
_UPLOAD_PATH = re.compile(r"^/api/workspaces/[^/]+/files/?$")
_PIN_PATH = re.compile(r"^/api/workspaces/[^/]+/insights/?$")
_INSIGHT_PATH = re.compile(r"^/api/workspaces/[^/]+/insights/(?!order/?$)[^/]+/?$")
TOO_LARGE = "This request is too large."


class _TooLarge(Exception):
    pass


class BodyLimitMiddleware:
    """Answers 413 when a body is over its limit: at once from Content-Length, or while a chunked body arrives."""

    def __init__(self, app: ASGIApp, file_limit: int) -> None:
        self.app = app
        self.file_limit = file_limit

    def _limit(self, scope: Scope) -> tuple[int, str]:
        if scope["method"] == "POST" and _UPLOAD_PATH.match(scope["path"]):
            return self.file_limit + MULTIPART_OVERHEAD, f"Files can be up to {self.file_limit // MB} MB here."
        if (scope["method"] == "POST" and _PIN_PATH.match(scope["path"])) or (
            scope["method"] == "PATCH" and _INSIGHT_PATH.match(scope["path"])
        ):
            return INSIGHT_LIMIT, "This chart is too large to pin here."
        return DEFAULT_LIMIT, TOO_LARGE

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit, detail = self._limit(scope)
        reject = JSONResponse({"detail": detail}, status_code=413)
        for name, value in scope["headers"]:
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    break  # the server rejects a malformed length itself
                if declared > limit:
                    await reject(scope, receive, send)
                    return
                break

        received = 0
        over = False
        started = False

        async def counting_receive() -> Message:
            nonlocal received, over
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    over = True
                    raise _TooLarge
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if over:
                return  # the app's answer to a cut-off body (often a 400) gives way to the 413 below
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counting_receive, guarded_send)
        except Exception:
            if not over:
                raise  # anything after the body overflowed is that overflow's doing
        if over and not started:
            await reject(scope, receive, send)

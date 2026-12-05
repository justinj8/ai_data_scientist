"""In-memory rate limits for the public demo: per visitor, and per client IP as Fly reports it."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable

from fastapi import HTTPException, Request

from adsci.app.public.visitor import visitor_id

OVER_LIMIT = "You've hit the demo's limit for now. Try again later."
HOUR_S = 3600.0
DAY_S = 24 * HOUR_S
_PRUNE_ABOVE = 1000  # keys; past this, hit() drops keys whose hits have all expired


class SlidingWindow:
    """Allows `limit` hits per key within any `window_s` seconds."""

    def __init__(self, limit: int, window_s: float, clock: Callable[[], float] = time.monotonic):
        self.limit = limit
        self.window_s = window_s
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> bool:
        """Records a hit and returns True, or returns False (recording nothing) when the key is over its limit."""
        now = self._clock()
        with self._lock:
            if len(self._hits) > _PRUNE_ABOVE:
                for k in list(self._hits):
                    self._expire(k, now)
            q = self._hits.get(key)
            if q is not None:
                self._expire(key, now)
                q = self._hits.get(key)
            if q is not None and len(q) >= self.limit:
                return False
            if q is None:
                q = self._hits[key] = deque()
            q.append(now)
            return True

    def _expire(self, key: str, now: float) -> None:
        q = self._hits[key]
        while q and now - q[0] >= self.window_s:
            q.popleft()
        if not q:
            del self._hits[key]


def _client_ip(request: Request) -> str | None:
    # Only Fly's own header: X-Forwarded-For is client-controlled.
    return request.headers.get("fly-client-ip")


class RateLimit:
    """A route dependency. Its windows live on the app, so each app (and each test) counts on its own."""

    def __init__(self, name: str, per_visitor: int, per_ip: int, window_s: float):
        self.name = name
        self.per_visitor = per_visitor
        self.per_ip = per_ip
        self.window_s = window_s

    def _windows(self, request: Request) -> tuple[SlidingWindow, SlidingWindow]:
        state = request.app.state
        if not hasattr(state, "rate_windows"):
            state.rate_windows = {}
            state.rate_windows_lock = threading.Lock()
        with state.rate_windows_lock:
            if self.name not in state.rate_windows:
                state.rate_windows[self.name] = (SlidingWindow(self.per_visitor, self.window_s),
                                                 SlidingWindow(self.per_ip, self.window_s))
            return state.rate_windows[self.name]

    def hit_ip(self, request: Request) -> None:
        """Counts one hit against the client's IP only; 429 when over. No-op locally or without the header."""
        ip = _client_ip(request)
        if request.app.state.settings.public and ip and not self._windows(request)[1].hit(ip):
            raise HTTPException(status_code=429, detail=OVER_LIMIT)

    async def __call__(self, request: Request) -> None:
        if not request.app.state.settings.public:
            return
        by_visitor, _ = self._windows(request)
        vid = visitor_id(request)
        if vid is not None and not by_visitor.hit(vid):
            raise HTTPException(status_code=429, detail=OVER_LIMIT)
        self.hit_ip(request)


def rate_limited(name: str, per_visitor: int, per_ip: int, window_s: float) -> RateLimit:
    return RateLimit(name, per_visitor, per_ip, window_s)


ask_limit = rate_limited("ask", per_visitor=30, per_ip=120, window_s=HOUR_S)
upload_limit = rate_limited("upload", per_visitor=30, per_ip=120, window_s=HOUR_S)
create_limit = rate_limited("create", per_visitor=10, per_ip=30, window_s=DAY_S)
connect_limit = rate_limited("connect", per_visitor=20, per_ip=60, window_s=HOUR_S)

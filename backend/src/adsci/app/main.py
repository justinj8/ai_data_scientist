"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import logging
import mimetypes
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from adsci.agent.orchestrator import Orchestrator
from adsci.agent.verifier import Verifier
from adsci.app.boundary import SandboxBoundaryMiddleware
from adsci.app.public import limits
from adsci.app.public.bodylimit import BodyLimitMiddleware
from adsci.app.public.keys import install_log_redaction
from adsci.app.public.visitor import VisitorMiddleware
from adsci.app.routes import (
    auth,
    briefing,
    chat,
    context,
    dashboard,
    data,
    datasets,
    insights,
    internal,
    models,
    preferences,
    public,
    workspaces,
)
from adsci.app.sessions import SessionManager
from adsci.app.store import WorkspaceStore
from adsci.auth.chatgpt import ChatGPTAuth
from adsci.auth.grok import GrokAuth
from adsci.auth.store import CredentialStore, load_store_key
from adsci.briefing.runner import BriefingRunner
from adsci.config import Settings, get_settings
from adsci.kernel.pool import BUSY_MESSAGE, PoolExhausted
from adsci.llm.registry import AdapterFactory, ModelRegistry
from adsci.tools.base import default_registry

REAP_INTERVAL_S = 300
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
# Modules that startup leaves out and the first briefing, question or export needs: plotly, scikit-learn,
# statsmodels and the provider SDKs, about three seconds of imports on a shared CPU.
WARM_MODULES = (
    "adsci.briefing.planner",
    "adsci.analytics.modeling",
    "adsci.analytics.stats",
    "adsci.analytics.experiments",
    "adsci.analytics.forecasting",
    "adsci.analytics.anomalies",
    "adsci.analytics.segmentation",
    "anthropic",
    "openai",
    "adsci.exports.notebook",
)
WARM_DELAY_S = 0.2  # let the server bind and answer the request that woke it first
log = logging.getLogger(__name__)


def warm_imports(orchestrator: Orchestrator) -> None:
    """Import the slow modules and build the tool registry, so the first real request rarely pays for them.

    Runs in a worker thread after startup. A request that needs a module still being imported here waits on
    Python's per-module import lock rather than importing it a second time. Failures are logged, never raised:
    the request that needs the module will import it (and report the error) itself.
    """
    t0 = time.monotonic()
    for name in WARM_MODULES:
        try:
            importlib.import_module(name)
        except Exception:  # noqa: BLE001 - warm-up is best-effort
            log.warning("warm-up: importing %s failed", name, exc_info=True)
    try:
        orchestrator.registry  # noqa: B018 - builds the registry, importing every tool
    except Exception:  # noqa: BLE001
        log.warning("warm-up: building the tool registry failed", exc_info=True)
    log.info("warm-up: imports done in %.1fs", time.monotonic() - t0)


async def _warm_up(orchestrator: Orchestrator) -> None:
    await asyncio.sleep(WARM_DELAY_S)
    try:
        await asyncio.to_thread(warm_imports, orchestrator)
    except Exception:  # noqa: BLE001 - never let the warm-up take the app down
        log.warning("warm-up failed", exc_info=True)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    # Owner-only: holds the encrypted credential store, its key file and uploads.
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.data_dir.chmod(0o700)
    workspace_store = WorkspaceStore(settings.data_dir / "adsci.db", load_store_key(settings))
    sessions = SessionManager(settings, workspace_store)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async def reaper() -> None:
            while True:
                await asyncio.sleep(REAP_INTERVAL_S)
                await asyncio.to_thread(sessions.reap_idle, datetime.now(UTC))

        loop = asyncio.get_running_loop()

        async def cancel(wid: str) -> None:
            app.state.briefings.cancel(wid)

        def cancel_briefing(wid: str) -> None:
            # Called from the sweep's thread: the briefing's task belongs to the event loop.
            asyncio.run_coroutine_threadsafe(cancel(wid), loop).result(timeout=10)

        async def sweeper() -> None:
            while True:
                await asyncio.sleep(limits.SWEEP_INTERVAL_S)
                try:
                    await asyncio.to_thread(
                        limits.sweep_idle, sessions, workspace_store, datetime.now(UTC), cancel_briefing
                    )
                except Exception:  # noqa: BLE001 - keep sweeping on the next tick
                    log.warning("idle sweep failed", exc_info=True)

        app.state.briefings.bind(loop)
        tasks = [asyncio.create_task(reaper())]
        if settings.public:
            tasks.append(asyncio.create_task(sweeper()))
        if settings.warm_imports:
            # Cancelling it on shutdown stops the wait, not an import already running in its thread; that one
            # finishes on its own (the interpreter joins the worker at exit).
            tasks.append(asyncio.create_task(_warm_up(app.state.orchestrator)))
        try:
            yield
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await app.state.briefings.shutdown()
            await asyncio.to_thread(sessions.close_all)

    app = FastAPI(title="Apollo: The AI Data Scientist", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings

    @app.exception_handler(PoolExhausted)
    async def busy(request: Request, exc: PoolExhausted) -> JSONResponse:
        # Every sandbox kernel is taken; inside the Ask stream the orchestrator answers this itself.
        return JSONResponse({"detail": BUSY_MESSAGE}, status_code=503)

    hosts = list(settings.allowed_hosts)
    if settings.kernel_users:
        # Kernels call the data bridge on loopback even when the public host list replaces the defaults;
        # the boundary below keeps loopback callers to /internal/ and the health check.
        hosts += [h for h in LOOPBACK_HOSTS if h not in hosts]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)
    if settings.kernel_users:
        # Sandboxed kernels (Docker) must not reach the control API through localhost.
        app.add_middleware(SandboxBoundaryMiddleware)
    if settings.public and not settings.kernel_users:
        log.warning(
            "PUBLIC MODE WITHOUT SANDBOXED KERNELS: visitors' analysis code will run as the app's own user, with "
            "its files and network. Set ADSCI_KERNEL_USERS (the Docker image does) before exposing this server."
        )
    if settings.public:
        app.add_middleware(VisitorMiddleware, secret=load_store_key(settings), secure=settings.cookie_secure)
        # Outermost, so an oversized body is refused before anything reads it.
        app.add_middleware(BodyLimitMiddleware, file_limit=limits.max_upload_bytes(settings))
        install_log_redaction()
    app.state.store = workspace_store
    app.state.sessions = sessions
    store = CredentialStore(settings.data_dir / "credentials.enc", load_store_key(settings))
    app.state.credentials = store
    app.state.adapters = AdapterFactory(store)
    app.state.models = ModelRegistry(store, lambda provider: app.state.adapters(provider))
    app.state.briefings = BriefingRunner(settings, app.state.models, workspace_store)
    # The factory, not the registry: building it imports every tool, which startup must not wait for.
    app.state.orchestrator = Orchestrator(default_registry, Verifier(settings), settings)
    app.state.chatgpt = ChatGPTAuth(store, settings)
    app.state.grok = GrokAuth(store, client_id=settings.xai_oauth_client_id)
    app.state.adapters.token_providers["chatgpt_plan"] = lambda cred: app.state.chatgpt.token
    app.state.adapters.token_providers["supergrok_plan"] = lambda cred: app.state.grok.token

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/config")
    def config() -> dict[str, bool]:
        return {"public": settings.public, "demo_db": settings.demo_db}

    app.include_router(workspaces.router)
    app.include_router(data.router)
    app.include_router(datasets.router)
    app.include_router(internal.router)
    app.include_router(models.router)
    app.include_router(auth.router)
    app.include_router(chat.router)
    app.include_router(insights.router)
    app.include_router(context.router)
    app.include_router(briefing.router)
    app.include_router(dashboard.router)
    app.include_router(preferences.router)
    app.include_router(public.router)
    if settings.static_dir is not None and (settings.static_dir / "index.html").exists():
        _mount_frontend(app, settings.static_dir)
    return app


def _mount_frontend(app: FastAPI, dist) -> None:
    """Serve the built single-page app; unknown non-API paths fall back to index.html."""
    root = dist.resolve()
    # The slim Python image has no mime.types, so .webp (the UI's illustrations) would go out as octet-stream.
    mimetypes.add_type("image/webp", ".webp")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith(("api/", "internal/")):
            raise HTTPException(status_code=404)
        target = (root / path).resolve()
        if path and target.is_relative_to(root) and target.is_file():
            # Files under assets/ carry a content hash in their name, so a copy never goes stale.
            hashed = target.is_relative_to(root / "assets")
            return FileResponse(target, headers={"Cache-Control": _IMMUTABLE if hashed else _REVALIDATE})
        # The page names the current assets: check it on every visit, so an upgrade shows at once.
        return FileResponse(root / "index.html", headers={"Cache-Control": _REVALIDATE})


_IMMUTABLE = "public, max-age=31536000, immutable"
_REVALIDATE = "no-cache"


def server_config(app: FastAPI, settings: Settings):
    """The uvicorn configuration the app is served with."""
    import uvicorn

    # No proxy sits in front of the app, so never trust X-Forwarded-For: a sandboxed kernel calling over
    # localhost could otherwise claim to be the browser and get past the sandbox boundary check.
    return uvicorn.Config(app, host=settings.host, port=settings.port, proxy_headers=False, forwarded_allow_ips="")


def run() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.Server(server_config(create_app(settings), settings)).run()

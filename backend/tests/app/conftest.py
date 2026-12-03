import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from adsci.app.main import create_app
from adsci.config import Settings
from adsci.llm.fake import FakeAdapter
from adsci.llm.types import ModelInfo, TextDelta, ToolCallEvent, ToolCallPart, TurnEnd, Usage

MODEL = ModelInfo(id="fake-model", provider="fake", family="other", display_name="Fake")
U = Usage(input_tokens=1, output_tokens=1)


@pytest.fixture
def sample_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "sample_data" / "out"


@pytest.fixture
def fake_models() -> FakeAdapter:
    """One scripted question: a SQL count on the uploaded orders file, then an answer."""
    return FakeAdapter([
        [TextDelta(text="Plan: count orders."), ToolCallEvent(call=ToolCallPart(id="c", name="run_sql", arguments={
            "source": "files", "query": "select count(*) as n from orders", "purpose": "count"})),
         TurnEnd(stop_reason="tool_use", usage=U, provider_state={"opaque": [1, 2]})],
        [TextDelta(text="There are 71630 orders."), TurnEnd(stop_reason="end_turn", usage=U)],
    ], json_responses=[{"issues": []}])


@pytest.fixture
def wid(client) -> str:
    return client.post("/api/workspaces", json={"name": "W"}).json()["id"]


class SlowAdapter(FakeAdapter):
    """Answers every turn after a one-second pause, so an ask stays in flight long enough to collide."""

    def __init__(self) -> None:
        super().__init__(lambda messages: [TextDelta(text="Done."), TurnEnd(stop_reason="end_turn", usage=U)])

    async def stream(self, **kw):
        await asyncio.sleep(1)
        async for ev in super().stream(**kw):
            yield ev


@pytest.fixture
def live_app_with_slow_fake(live_app):
    app, base = live_app

    async def resolve(key):
        return SlowAdapter(), MODEL

    app.state.models.resolve = resolve
    wid = httpx.post(f"{base}/api/workspaces", json={"name": "Slow"}).json()["id"]
    return app, base, wid


@pytest.fixture
def public_client(tmp_path):
    """Two visitors (separate cookie jars) of one public app. TestClient speaks plain http, so no Secure cookie."""
    settings = Settings(data_dir=tmp_path / "pub", secret_key_file=tmp_path / "pub.key", public=True, cookie_secure=False)
    app = create_app(settings)
    with TestClient(app) as a:  # the lifespan runs once, on this client
        yield a, TestClient(app)

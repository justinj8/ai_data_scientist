import io

import pytest

from adsci.llm.registry import ModelRegistry
from tests.app.test_briefing_routes import SMALL_CSV, poll


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/credentials"),
    ("PUT", "/api/credentials/anthropic/api-key"),
    ("DELETE", "/api/credentials/anthropic"),
    ("POST", "/api/auth/chatgpt/start"),
    ("POST", "/api/auth/grok/start"),
    ("GET", "/api/auth/grok/status"),
    ("POST", "/api/auth/openai/logout"),
    ("GET", "/auth/callback"),
])
def test_credentials_and_auth_routes_404(public_client, method, path):
    a, _ = public_client
    kw = {"json": {"api_key": "sk-test-123"}} if method == "PUT" else {}
    assert a.request(method, path, **kw).status_code == 404


def test_connection_routes_404(public_client):
    a, _ = public_client
    wid = a.get("/api/workspaces").json()["workspaces"][0]["id"]
    cfg = {"dialect": "sqlite", "database": "x.db"}
    assert a.post("/api/connections/test", json=cfg).status_code == 404
    assert a.post(f"/api/workspaces/{wid}/connections", json={"name": "db", "config": cfg}).status_code == 404
    assert a.post(f"/api/workspaces/{wid}/sources/x/reconnect").status_code == 404


def test_preferences_read_only(public_client):
    a, _ = public_client
    assert a.get("/api/preferences").json() == {"ai_briefing": False}
    assert a.patch("/api/preferences", json={"ai_briefing": True}).status_code == 404
    assert a.get("/api/preferences").json() == {"ai_briefing": False}


class _NoModels(ModelRegistry):
    def __init__(self) -> None:  # no providers at all
        self.calls: list = []

    async def resolve(self, key):
        self.calls.append(key)  # the runner swallows errors, so record the call rather than only raise
        raise AssertionError("a public briefing must not resolve a model")


def test_briefing_never_resolves_a_model(public_client):
    a, _ = public_client
    wid = a.get("/api/workspaces").json()["workspaces"][0]["id"]
    models = a.app.state.briefings.models = _NoModels()
    r = a.post(f"/api/workspaces/{wid}/files", files={"file": ("small.csv", io.BytesIO(SMALL_CSV.encode()), "text/csv")})
    assert r.status_code == 200, r.text
    st = poll(lambda: a.get(f"/api/workspaces/{wid}/briefing").json(), until=lambda s: s["state"] in ("ready", "error"))
    assert st["state"] == "ready" and st["briefing"]["worded_by"] == "template"
    assert models.calls == []


def test_local_mode_unchanged(client):
    assert client.get("/api/credentials").status_code == 200
    assert client.get("/api/preferences").json() == {"ai_briefing": True}


def test_public_mode_without_sandboxed_kernels_warns(tmp_path, caplog):
    from adsci.app.main import create_app
    from adsci.config import Settings

    with caplog.at_level("WARNING", logger="adsci.app.main"):
        create_app(Settings(data_dir=tmp_path / "a", secret_key_file=tmp_path / "k", public=True))
    assert "WITHOUT SANDBOXED KERNELS" in caplog.text
    caplog.clear()
    with caplog.at_level("WARNING", logger="adsci.app.main"):
        create_app(Settings(data_dir=tmp_path / "b", secret_key_file=tmp_path / "k", public=True, kernel_users=["k0"]))
        create_app(Settings(data_dir=tmp_path / "c", secret_key_file=tmp_path / "k"))
    assert "WITHOUT SANDBOXED KERNELS" not in caplog.text

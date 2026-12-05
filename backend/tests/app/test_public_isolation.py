import re
import tempfile
from pathlib import Path

import pytest

from adsci.app.main import create_app
from adsci.app.public.visitor import VISITOR_COOKIE
from adsci.config import Settings


def _wid_routes() -> list[tuple[str, str]]:
    """Every (method, path) in the OpenAPI schema whose path has {wid}."""
    with tempfile.TemporaryDirectory() as d:
        app = create_app(Settings(data_dir=Path(d) / "data", secret_key_file=Path(d) / "k"))
        paths = app.openapi()["paths"]
    return sorted(
        (m.upper(), p) for p, ops in paths.items() if "{wid}" in p for m in ops if m in ("get", "post", "put", "patch", "delete")
    )


ROUTES = _wid_routes()


def _fill(path: str, wid: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: wid if m.group(1) == "wid" else "x", path)


def test_config_reports_public_flag(public_client, client):
    a, _ = public_client
    assert a.get("/api/config").json() == {"public": True, "demo_db": False}
    assert client.get("/api/config").json() == {"public": False, "demo_db": False}


def test_visitor_without_cookie_gets_new_id_and_workspace(public_client):
    a, _ = public_client
    r = a.get("/api/workspaces")
    assert VISITOR_COOKIE in r.headers["set-cookie"]
    cookie = r.headers["set-cookie"]
    for attr in ("HttpOnly", "Max-Age=2592000", "SameSite=Lax", "Path=/"):
        assert attr in cookie
    assert len(r.json()["workspaces"]) == 1
    # The cookie is kept, so the same visitor sees the same workspace and gets no new cookie.
    r2 = a.get("/api/workspaces")
    assert "set-cookie" not in r2.headers
    assert [w["id"] for w in r2.json()["workspaces"]] == [w["id"] for w in r.json()["workspaces"]]


def test_tampered_cookie_is_replaced(public_client):
    a, _ = public_client
    a.cookies.set(VISITOR_COOKIE, "abc.def")
    r = a.get("/api/workspaces")
    assert f"{VISITOR_COOKIE}=" in r.headers["set-cookie"]
    assert "abc.def" not in r.headers["set-cookie"]
    assert len(r.json()["workspaces"]) == 1


def test_list_shows_only_own(public_client):
    a, b = public_client
    a_ids = {w["id"] for w in a.get("/api/workspaces").json()["workspaces"]}
    b_ids = {w["id"] for w in b.get("/api/workspaces").json()["workspaces"]}
    assert a_ids and b_ids and not a_ids & b_ids
    made = a.post("/api/workspaces", json={"name": "Mine"}).json()["id"]
    assert made in {w["id"] for w in a.get("/api/workspaces").json()["workspaces"]}
    assert made not in {w["id"] for w in b.get("/api/workspaces").json()["workspaces"]}


def test_route_table_is_not_empty():
    assert len(ROUTES) >= 30


def test_no_hidden_wid_route():
    """A route left out of the schema would escape the isolation table below."""
    routes = Path(__file__).resolve().parents[2] / "src" / "adsci" / "app" / "routes"
    for f in routes.glob("*.py"):
        for line in f.read_text().splitlines():
            assert not ("{wid}" in line and "include_in_schema=False" in line), f"{f.name}: {line}"


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_other_visitors_workspace_is_404_on_every_route(public_client, method, path):
    a, b = public_client
    wid = a.get("/api/workspaces").json()["workspaces"][0]["id"]
    b.get("/api/workspaces")  # B has a cookie now
    url = _fill(path, wid)
    if path.endswith("/files"):
        r = b.request(method, url, files={"file": ("a.csv", b"x\n1\n")})
    else:
        r = b.request(method, url, json={})
    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "Workspace not found."


def test_owner_still_reaches_own_workspace(public_client):
    a, _ = public_client
    wid = a.get("/api/workspaces").json()["workspaces"][0]["id"]
    assert a.get(f"/api/workspaces/{wid}/insights").status_code == 200
    assert a.patch(f"/api/workspaces/{wid}", json={"name": "Renamed"}).json()["name"] == "Renamed"


def test_internal_bridge_not_cookie_gated(public_client):
    a, _ = public_client
    r = a.post("/internal/sessions/nope/sql", json={"query": "select 1"})
    assert r.status_code == 404  # no such running session: the bridge's own check, not a visitor check
    assert "set-cookie" not in r.headers
    assert "set-cookie" not in a.get("/api/health").headers


def test_store_owner_migration_count_and_idle(tmp_path):
    import sqlite3
    from datetime import UTC, datetime, timedelta

    from cryptography.fernet import Fernet

    from adsci.app.store import WorkspaceStore

    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)  # a database from before owners existed
    conn.execute("CREATE TABLE workspaces(id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL, "
                 "updated_at TEXT NOT NULL, model_key TEXT)")
    conn.execute("INSERT INTO workspaces VALUES ('old', 'Old', '2020-01-01T00:00:00+00:00', '2020-01-01T00:00:00+00:00', NULL)")
    conn.commit()
    conn.close()
    key = Fernet.generate_key()
    store = WorkspaceStore(db, key)
    WorkspaceStore(db, key)  # reopening is idempotent
    assert store.get("old").owner is None
    store.create("Mine", owner="v1")
    store.create("Also", owner="v1")
    store.create("Theirs", owner="v2")
    assert store.count_owned("v1") == 2
    assert {w.name for w in store.list("v2")} == {"Theirs"}
    assert len(store.list()) == 4
    assert store.idle_since(datetime.now(UTC) - timedelta(days=1)) == ["old"]


async def test_list_without_a_visitor_lists_nothing_in_public_mode(public_client):
    """Only the visitor middleware sets an id; if a request ever arrived without one, it must not list everyone's."""
    from fastapi import HTTPException
    from starlette.requests import Request

    from adsci.app.routes.workspaces import list_workspaces

    a, _ = public_client
    a.get("/api/workspaces")  # someone's workspace exists
    req = Request({"type": "http", "app": a.app, "method": "GET", "path": "/api/workspaces", "headers": [],
                   "state": {}})
    with pytest.raises(HTTPException) as e:
        await list_workspaces(req)
    assert e.value.status_code == 404

from datetime import UTC, datetime, timedelta

from adsci.app.public import limits

MB = 1024 * 1024
THREE = "You can have up to 3 workspaces. Delete one to make another."


def _csv(n_bytes: int) -> bytes:
    head = b"a,b\n"
    row = b"1,2\n"
    return head + row * max(0, (n_bytes - len(head)) // len(row))


def _first_wid(c) -> str:
    return c.get("/api/workspaces").json()["workspaces"][0]["id"]


def _backdate(app, wid: str, hours: int) -> None:
    old = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
    app.state.store._run("UPDATE workspaces SET updated_at = ? WHERE id = ?", (old, wid))


def test_fourth_workspace_refused(public_client):
    a, _ = public_client
    wid = _first_wid(a)  # the default one
    assert a.post("/api/workspaces", json={"name": "Two"}).status_code == 200
    assert a.post("/api/workspaces", json={"name": "Three"}).status_code == 200
    r = a.post("/api/workspaces", json={"name": "Four"})
    assert r.status_code == 429
    assert r.json()["detail"] == THREE
    r = a.post(f"/api/workspaces/{wid}/duplicate")
    assert r.status_code == 429
    assert r.json()["detail"] == THREE


def test_cap_is_per_visitor(public_client):
    a, b = public_client
    _first_wid(a)
    a.post("/api/workspaces", json={"name": "Two"})
    a.post("/api/workspaces", json={"name": "Three"})
    assert b.post("/api/workspaces", json={"name": "Mine"}).status_code == 200


def test_upload_over_25mb_refused(public_client):
    a, _ = public_client
    wid = _first_wid(a)
    r = a.post(f"/api/workspaces/{wid}/files", files={"file": ("big.csv", _csv(26 * MB), "text/csv")})
    assert r.status_code == 413
    assert "25 MB" in r.json()["detail"]


def test_local_mode_keeps_its_own_file_limit(client, monkeypatch):
    monkeypatch.setattr(limits, "PUBLIC_FILE_BYTES", 1 * MB)
    wid = client.post("/api/workspaces", json={"name": "W"}).json()["id"]
    r = client.post(f"/api/workspaces/{wid}/files", files={"file": ("big.csv", _csv(2 * MB), "text/csv")})
    assert r.status_code == 200


def test_workspace_byte_cap_counts_existing_files(public_client, monkeypatch):
    monkeypatch.setattr(limits, "PUBLIC_WORKSPACE_BYTES", 1 * MB)
    a, _ = public_client
    wid = _first_wid(a)
    body = _csv(int(0.6 * MB))
    r1 = a.post(f"/api/workspaces/{wid}/files", files={"file": ("one.csv", body, "text/csv")})
    assert r1.status_code == 200
    r2 = a.post(f"/api/workspaces/{wid}/files", files={"file": ("two.csv", body, "text/csv")})
    assert r2.status_code == 413
    assert "full" in r2.json()["detail"]
    tables = a.get(f"/api/workspaces/{wid}/schema").json()["sources"][0]["tables"]
    assert [t["name"] for t in tables] == ["one"]
    uploads = a.app.state.sessions._dir(wid) / "uploads"
    assert not (uploads / "two.csv").exists()


def test_sweep_deletes_idle_workspace_and_files(public_client):
    a, _ = public_client
    wid = _first_wid(a)
    a.post(f"/api/workspaces/{wid}/files", files={"file": ("one.csv", _csv(1000), "text/csv")})
    app = a.app
    _backdate(app, wid, 25)
    d = app.state.sessions._dir(wid)
    assert d.exists()
    assert limits.sweep_idle(app.state.sessions, app.state.store, datetime.now(UTC)) == 1
    assert not d.exists()
    assert app.state.store.get(wid) is None


def test_swept_workspace_answers_404(public_client):
    a, _ = public_client
    wid = _first_wid(a)
    _backdate(a.app, wid, 25)
    limits.sweep_idle(a.app.state.sessions, a.app.state.store, datetime.now(UTC))
    assert a.get(f"/api/workspaces/{wid}/schema").status_code == 404


def test_sweep_skips_recent_and_unowned(public_client, client):
    a, _ = public_client
    recent = _first_wid(a)
    app = a.app
    local = app.state.store.create("Local")  # no owner
    _backdate(app, local.id, 48)
    assert limits.sweep_idle(app.state.sessions, app.state.store, datetime.now(UTC)) == 0
    assert app.state.store.get(recent) is not None
    assert app.state.store.get(local.id) is not None


def test_workspace_bytes_sums_nested_files(tmp_path):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "a").write_bytes(b"123")
    (tmp_path / "b").write_bytes(b"45")
    assert limits.workspace_bytes(tmp_path) == 5
    assert limits.workspace_bytes(tmp_path / "missing") == 0

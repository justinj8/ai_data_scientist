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


def test_sweep_continues_after_a_failed_delete(public_client, monkeypatch):
    a, _ = public_client
    app = a.app
    first = _first_wid(a)
    second = a.post("/api/workspaces", json={"name": "Two"}).json()["id"]
    _backdate(app, first, 25)
    _backdate(app, second, 25)
    sessions, store = app.state.sessions, app.state.store
    real_delete = sessions.delete

    def flaky(wid):
        if wid == first:
            store.delete(wid)  # the visitor deleted it after the sweep listed it
        real_delete(wid)  # raises 404 for the vanished row

    monkeypatch.setattr(sessions, "delete", flaky)
    monkeypatch.setattr(store, "idle_since", lambda cutoff: [first, second])
    assert limits.sweep_idle(sessions, store, datetime.now(UTC)) == 1
    assert store.get(second) is None


def _updated(app, wid):
    return app.state.store.get(wid).updated_at


def test_request_moves_updated_at_forward(public_client):
    a, _ = public_client
    wid = _first_wid(a)
    _backdate(a.app, wid, 25)
    assert a.get(f"/api/workspaces/{wid}/schema").status_code == 200
    assert _updated(a.app, wid) > datetime.now(UTC) - timedelta(minutes=1)


def test_activity_is_throttled(public_client, monkeypatch):
    from adsci.app.public import visitor

    a, _ = public_client
    wid = _first_wid(a)
    calls = []
    monkeypatch.setattr(a.app.state.store, "touch", lambda w: calls.append(w))
    now = [1_000_000.0]
    monkeypatch.setattr(visitor, "_clock", lambda: now[0])
    a.get(f"/api/workspaces/{wid}/schema")
    a.get(f"/api/workspaces/{wid}/schema")
    assert calls == [wid]
    now[0] += visitor.TOUCH_INTERVAL_S + 1
    a.get(f"/api/workspaces/{wid}/schema")
    assert calls == [wid, wid]


def test_used_workspace_is_not_swept(public_client):
    a, _ = public_client
    wid = _first_wid(a)
    _backdate(a.app, wid, 25)
    a.get(f"/api/workspaces/{wid}/schema")
    assert limits.sweep_idle(a.app.state.sessions, a.app.state.store, datetime.now(UTC)) == 0
    assert a.app.state.store.get(wid) is not None


def test_sweep_cancels_the_briefing_before_deleting(public_client, monkeypatch):
    a, _ = public_client
    wid = _first_wid(a)
    sessions, store = a.app.state.sessions, a.app.state.store
    _backdate(a.app, wid, 25)
    events = []
    real_delete = sessions.delete
    monkeypatch.setattr(sessions, "delete", lambda w: events.append(("delete", w)) or real_delete(w))
    assert limits.sweep_idle(sessions, store, datetime.now(UTC), lambda w: events.append(("cancel", w))) == 1
    assert events == [("cancel", wid), ("delete", wid)]


def test_scheduled_sweep_cancels_briefings_on_the_event_loop(tmp_path, monkeypatch):
    """The app's own sweep hands each swept workspace's briefing to the loop that owns its task."""
    import threading
    import time

    from fastapi.testclient import TestClient

    from adsci.app.main import create_app
    from adsci.config import Settings

    seen = []

    def fake_sweep(sessions, store, now, cancel_briefing=None):
        cancel_briefing("w-idle")
        return 1

    monkeypatch.setattr(limits, "SWEEP_INTERVAL_S", 0.01)
    monkeypatch.setattr(limits, "sweep_idle", fake_sweep)
    app = create_app(Settings(data_dir=tmp_path / "d", secret_key_file=tmp_path / "k", public=True, cookie_secure=False))
    monkeypatch.setattr(app.state.briefings, "cancel", lambda w: seen.append((w, threading.current_thread().name)))
    with TestClient(app):
        for _ in range(200):
            if seen:
                break
            time.sleep(0.01)
    assert seen and seen[0][0] == "w-idle"
    assert not seen[0][1].startswith("asyncio_")  # ran on the loop's thread, not the sweep's worker thread


def test_pinned_charts_count_toward_the_workspace_cap(public_client, monkeypatch):
    monkeypatch.setattr(limits, "PUBLIC_WORKSPACE_BYTES", 1 * MB)
    a, _ = public_client
    wid = _first_wid(a)
    pin = {"title": "Big", "block": {"type": "text", "text": "x" * int(0.6 * MB), "format": "plain"}}
    first = a.post(f"/api/workspaces/{wid}/insights", json=pin)
    assert first.status_code == 200
    r = a.post(f"/api/workspaces/{wid}/insights", json=pin)
    assert r.status_code == 413 and "pinned chart" in r.json()["detail"]
    assert len(a.get(f"/api/workspaces/{wid}/insights").json()["insights"]) == 1
    r = a.patch(f"/api/workspaces/{wid}/insights/{first.json()['id']}", json={"note": "y" * int(0.5 * MB)})
    assert r.status_code == 413
    # Files and pins share the one budget.
    r = a.post(f"/api/workspaces/{wid}/files", files={"file": ("one.csv", _csv(int(0.5 * MB)), "text/csv")})
    assert r.status_code == 413

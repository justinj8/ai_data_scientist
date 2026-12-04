"""Public mode refuses oversized bodies before any route, dependency or parser sees them."""

from adsci.app.public import bodylimit

MB = 1024 * 1024


def _wid(c) -> str:
    return c.get("/api/workspaces").json()["workspaces"][0]["id"]


def _chunks(total: int, size: int = 64 * 1024):
    sent = 0
    while sent < total:
        n = min(size, total - sent)
        sent += n
        yield b"x" * n


def test_oversized_upload_refused_from_its_declared_length(public_client):
    a, b = public_client
    theirs = _wid(b)
    _wid(a)
    # Another visitor's workspace: the length alone answers, before the ownership check could say 404.
    r = a.post(f"/api/workspaces/{theirs}/files", content=b"x" * (27 * MB),
               headers={"content-type": "multipart/form-data; boundary=x"})
    assert r.status_code == 413
    assert r.json()["detail"] == "Files can be up to 25 MB here."


def test_oversized_json_body_refused(public_client):
    a, _ = public_client
    wid = _wid(a)
    r = a.post(f"/api/workspaces/{wid}/ask", json={"question": "x" * (2 * MB)})
    assert r.status_code == 413
    assert r.json()["detail"] == bodylimit.TOO_LARGE


def test_oversized_chunked_body_refused(public_client):
    a, _ = public_client
    wid = _wid(a)
    r = a.post(f"/api/workspaces/{wid}/ask", content=_chunks(2 * MB), headers={"content-type": "application/json"})
    assert "content-length" not in r.request.headers
    assert r.status_code == 413
    assert r.json()["detail"] == bodylimit.TOO_LARGE
    r = a.post(f"/api/workspaces/{wid}/files", content=_chunks(27 * MB),
               headers={"content-type": "multipart/form-data; boundary=x"})
    assert r.status_code == 413


def test_normal_requests_pass(public_client):
    a, _ = public_client
    wid = _wid(a)
    r = a.post(f"/api/workspaces/{wid}/files", files={"file": ("one.csv", b"a,b\n1,2\n", "text/csv")})
    assert r.status_code == 200
    r = a.patch(f"/api/workspaces/{wid}", json={"name": "Renamed"})
    assert r.status_code == 200
    # A small chunked body still reaches the route.
    r = a.post("/api/workspaces", content=_chunks(20), headers={"content-type": "application/json"})
    assert r.status_code == 422


def test_local_mode_has_no_body_limit(client):
    r = client.post("/api/workspaces", json={"name": "x" * (2 * MB)})
    assert r.status_code == 422  # the route's own validation, not a size refusal


def test_pinned_charts_get_a_larger_limit(public_client):
    a, _ = public_client
    wid = _wid(a)
    # A chart over many rows serializes past 1 MB; pinning or editing it must still reach the route.
    big = {"kind": "chart", "x": "x" * (3 * MB)}
    r = a.post(f"/api/workspaces/{wid}/insights", json={"block": big})
    assert r.status_code != 413
    r = a.patch(f"/api/workspaces/{wid}/insights/nope", json={"block": big})
    assert r.status_code != 413
    r = a.post(f"/api/workspaces/{wid}/insights", json={"block": {"x": "x" * (11 * MB)}})
    assert r.status_code == 413
    # Reordering is a small body and keeps the general limit.
    r = a.put(f"/api/workspaces/{wid}/insights/order", json={"ids": ["x" * (2 * MB)]})
    assert r.status_code == 413

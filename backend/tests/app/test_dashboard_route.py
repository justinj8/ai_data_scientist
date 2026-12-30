import json

from .test_chat_route import SAMPLE


def _workspace(client, *files):
    wid = client.post("/api/workspaces").json()["id"]
    for name in files:
        with open(SAMPLE / name, "rb") as f:
            client.post(f"/api/workspaces/{wid}/files", files={"file": (name, f, "text/csv")})
    return wid


def test_dashboard_picks_the_largest_table(client):
    wid = _workspace(client, "customers.csv", "orders.csv")
    r = client.post(f"/api/workspaces/{wid}/dashboard", json={})
    assert r.status_code == 200
    out = r.json()
    json.dumps(out, allow_nan=False)
    assert (out["source"], out["table"]) == ("files", "orders")
    assert out["rows"] == 71_630 and out["table_rows"] == 71_630 and not out["sampled"]
    assert out["measure"] == "revenue" and out["date"] == "order_date" and out["grain"] == "month"
    assert {b["column"] for b in out["breakdowns"]} >= {"region", "channel"}


def test_dashboard_filters_and_named_table(client):
    wid = _workspace(client, "customers.csv", "orders.csv")
    body = {"source": "files", "table": "orders", "filters": [{"column": "region", "values": ["West"]}],
            "date_from": "2023-06-01", "date_to": "2023-06-30", "grain": "day"}
    out = client.post(f"/api/workspaces/{wid}/dashboard", json=body).json()
    assert 0 < out["rows"] < 71_630 and out["grain"] == "day"
    assert out["date_from"] == "2023-06-01"
    other = client.post(f"/api/workspaces/{wid}/dashboard", json={"source": "files", "table": "customers"}).json()
    assert other["table"] == "customers" and other["rows"] > 0


def test_dashboard_errors(client):
    wid = _workspace(client, "orders.csv")
    url = f"/api/workspaces/{wid}/dashboard"
    assert client.post(url, json={"source": "files", "table": "nope"}).status_code == 404
    assert client.post(url, json={"source": "nowhere", "table": "orders"}).status_code == 404
    bad = client.post(url, json={"source": "files", "table": "orders", "measure": "region"})
    assert bad.status_code == 422 and "numeric" in bad.json()["detail"]
    assert client.post(url, json={"surprise": 1}).status_code == 422


def test_dashboard_without_data(client):
    wid = client.post("/api/workspaces").json()["id"]
    out = client.post(f"/api/workspaces/{wid}/dashboard", json={}).json()
    assert out["empty"] is True and out["table"] is None


def test_upload_invalidates_the_cached_table(client):
    wid = _workspace(client, "orders.csv")
    url = f"/api/workspaces/{wid}/dashboard"
    first = client.post(url, json={"source": "files", "table": "orders"}).json()
    # Same name, fewer rows: the row count is part of the cache key, so the new file is read.
    lines = (SAMPLE / "orders.csv").read_text().splitlines()[:101]
    client.post(f"/api/workspaces/{wid}/files", files={"file": ("orders.csv", "\n".join(lines).encode(), "text/csv")})
    second = client.post(url, json={"source": "files", "table": "orders"}).json()
    assert first["rows"] == 71_630 and second["rows"] == 100


def test_same_row_count_reupload_invalidates_the_cached_table(client):
    wid = _workspace(client)
    url = f"/api/workspaces/{wid}/dashboard"
    client.post(f"/api/workspaces/{wid}/files", files={"file": ("t.csv", b"region,amount\nA,1\nB,2\n", "text/csv")})
    first = client.post(url, json={"source": "files", "table": "t"}).json()
    client.post(f"/api/workspaces/{wid}/files", files={"file": ("t.csv", b"region,amount\nC,1\nD,2\n", "text/csv")})
    second = client.post(url, json={"source": "files", "table": "t"}).json()
    labels = lambda out: json.dumps(out["breakdowns"])  # noqa: E731
    assert first["rows"] == second["rows"] == 2
    assert '"A"' in labels(first) and '"C"' in labels(second) and '"A"' not in labels(second)


def test_a_table_larger_than_the_load_is_sampled_at_random(client, monkeypatch):
    import adsci.app.routes.dashboard as dash

    monkeypatch.setattr(dash, "LOAD_ROWS", 5_000)
    wid = _workspace(client, "orders.csv")
    out = client.post(f"/api/workspaces/{wid}/dashboard", json={"source": "files", "table": "orders"}).json()
    assert out["rows"] == 5_000 and out["sampled"] and out["table_rows"] == 71_630
    assert out["trend"]["max"] > "2025-01-01"  # the sample spans the dates, not only the first rows

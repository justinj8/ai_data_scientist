"""Combined-dataset routes: datasets, preview, suggest, refresh, the data map, the remove-source guard, restarts."""

from __future__ import annotations

import io
from datetime import datetime

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from adsci.app.main import create_app
from adsci.combine.recipe import TableRef
from adsci.data.databases import ConnectionConfig
from tests.combine.conftest import (
    CUSTOMERS,
    DB,
    ORDERS,
    RECIPE_MANY_TO_MANY_ON_REGION,
    RECIPE_ORDERS_JOIN_CUSTOMERS,
    RECIPE_ORDERS_SUMMED_JOIN_TARGETS,
    SAMPLE_OUT,
    TARGETS,
)

SLUG = "orders_targets"
BAD_RECIPE = {**RECIPE_ORDERS_SUMMED_JOIN_TARGETS, "name": "bad", "keys": [{"left": "nope", "right": "month"}]}
UNREACHABLE = ConnectionConfig(engine="postgresql", host="127.0.0.1", port=1, database="x", username="u")


def _setup(client) -> str:
    """A workspace with the retail sample (files + the SQLite copy) and the uploaded workbook."""
    wid = client.post("/api/workspaces", json={"name": "Combine"}).json()["id"]
    assert client.post(f"/api/workspaces/{wid}/samples/retail").status_code == 200
    with open(SAMPLE_OUT / "retail_workbook.xlsx", "rb") as f:
        r = client.post(f"/api/workspaces/{wid}/files", files={"file": ("retail_workbook.xlsx", f)})
    assert r.status_code == 200, r.text
    return wid


def _create(client, wid, recipe=RECIPE_ORDERS_SUMMED_JOIN_TARGETS) -> dict:
    r = client.post(f"/api/workspaces/{wid}/datasets", json=recipe)
    assert r.status_code == 201, r.text
    return r.json()


def _sources(client, wid) -> dict[str, dict]:
    return {s["name"]: s for s in client.get(f"/api/workspaces/{wid}/schema").json()["sources"]}


def _datasets(client, wid) -> list[dict]:
    r = client.get(f"/api/workspaces/{wid}/datasets")
    assert r.status_code == 200, r.text
    return r.json()["datasets"]


@pytest.fixture
def wid_with_sample_and_workbook(client):
    return _setup(client)


@pytest.fixture
def wid_with_dataset(client):
    wid = _setup(client)
    return wid, _create(client, wid)


@pytest.fixture
def changed(client):
    """The workspaces whose briefing was told the data changed."""
    calls: list[str] = []
    client.app.state.briefings.schedule_soon = lambda s, force=False: calls.append(s.id)
    return calls


# --- datasets -------------------------------------------------------------------------------------------------


def test_dataset_routes_end_to_end(client, wid_with_sample_and_workbook, changed):
    wid = wid_with_sample_and_workbook
    r = client.post(f"/api/workspaces/{wid}/datasets/preview", json=RECIPE_ORDERS_SUMMED_JOIN_TARGETS)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["match"]["right_matched"] >= 46 and p["row_count"] == 48 and len(p["rows"]) == 48
    assert p["columns"] == ["order_date_month", "region", "revenue", "revenue_target"]
    assert changed == []  # a preview changes nothing

    d = _create(client, wid)
    assert (d["name"], d["slug"], d["status"], d["rows"]) == ("orders + targets", SLUG, "ok", 48)
    assert [s["table"] for s in d["snapshots"]] == ["orders"]
    assert changed == [wid]
    combined = _sources(client, wid)["combined"]
    assert combined["kind"] == "combined" and combined["dialect"] == "duckdb"
    assert {t["name"]: t["row_count"] for t in combined["tables"]} == {SLUG: 48}
    assert [x["id"] for x in _datasets(client, wid)] == [d["id"]]

    r = client.put(f"/api/workspaces/{wid}/datasets/{d['id']}",
                   json={**RECIPE_ORDERS_SUMMED_JOIN_TARGETS, "name": "sales vs targets"})
    assert r.status_code == 200, r.text
    assert (r.json()["id"], r.json()["name"], r.json()["slug"]) == (d["id"], "sales vs targets", "sales_vs_targets")
    assert {t["name"] for t in _sources(client, wid)["combined"]["tables"]} == {"sales_vs_targets"}

    assert client.delete(f"/api/workspaces/{wid}/datasets/{d['id']}").status_code == 204
    assert _datasets(client, wid) == [] and changed == [wid, wid, wid]
    assert _sources(client, wid)["combined"]["tables"] == []


def test_recipe_errors_are_422_messages(client, wid_with_sample_and_workbook):
    wid = wid_with_sample_and_workbook
    r = client.post(f"/api/workspaces/{wid}/datasets", json=BAD_RECIPE)
    assert r.status_code == 422
    assert isinstance(r.json()["detail"], list) and any("nope" in m for m in r.json()["detail"])
    assert all(isinstance(m, str) for m in r.json()["detail"])
    # a malformed recipe reads the same way: plain sentences, no pydantic error objects
    for body in ({**RECIPE_ORDERS_SUMMED_JOIN_TARGETS, "keys": []}, {"name": "x"},
                 {**RECIPE_ORDERS_SUMMED_JOIN_TARGETS, "typo": 1}, [1, 2]):
        r = client.post(f"/api/workspaces/{wid}/datasets/preview", json=body)
        assert r.status_code == 422, body
        assert r.json()["detail"] and all(isinstance(m, str) for m in r.json()["detail"]), r.json()
    r = client.post(f"/api/workspaces/{wid}/datasets/preview", json={**RECIPE_ORDERS_SUMMED_JOIN_TARGETS, "keys": []})
    assert r.json()["detail"] == ["A join needs at least one key pair."]
    # the explosion guard blocks a save, as a message
    r = client.post(f"/api/workspaces/{wid}/datasets", json=RECIPE_MANY_TO_MANY_ON_REGION)
    assert r.status_code == 422 and "Summarize one side first." in r.json()["detail"][0]
    assert _datasets(client, wid) == []


def test_unknown_dataset_is_404(client, wid_with_sample_and_workbook):
    wid = wid_with_sample_and_workbook
    assert client.put(f"/api/workspaces/{wid}/datasets/nope", json=RECIPE_ORDERS_SUMMED_JOIN_TARGETS).status_code == 404
    assert client.delete(f"/api/workspaces/{wid}/datasets/nope").status_code == 404
    assert client.post(f"/api/workspaces/{wid}/datasets/nope/refresh").status_code == 404
    assert client.get("/api/workspaces/nope/datasets").status_code == 404


def test_preview_while_editing_excludes_itself(client, wid_with_dataset):
    wid, d = wid_with_dataset
    self_join = {"name": "self", "kind": "stack", "inputs": [{"ref": {"dataset": d["id"]}}, {"ref": TARGETS}]}
    assert client.post(f"/api/workspaces/{wid}/datasets/preview", json=self_join).status_code == 200
    r = client.post(f"/api/workspaces/{wid}/datasets/preview?id={d['id']}", json=self_join)
    assert r.status_code == 422 and r.json()["detail"]


def test_refresh_routes(client, wid_with_dataset, changed):
    wid, d = wid_with_dataset
    before = datetime.fromisoformat(d["snapshots"][0]["taken_at"])
    r = client.post(f"/api/workspaces/{wid}/datasets/{d['id']}/refresh")
    assert r.status_code == 200, r.text
    [out] = r.json()["datasets"]
    assert out["id"] == d["id"] and out["status"] == "ok" and out["rows"] == 48
    assert datetime.fromisoformat(out["snapshots"][0]["taken_at"]) > before
    r = client.post(f"/api/workspaces/{wid}/snapshots/refresh")
    assert r.status_code == 200 and [x["id"] for x in r.json()["datasets"]] == [d["id"]]
    assert changed == [wid, wid]


def test_refresh_failure_keeps_the_snapshot(client, wid_with_dataset):
    wid, d = wid_with_dataset
    s = client.app.state.sessions.get(wid)

    def broken(sql, limit=None):
        raise RuntimeError("server closed the connection")

    s.sources[DB].query = broken
    r = client.post(f"/api/workspaces/{wid}/snapshots/refresh")
    assert r.status_code == 200, r.text
    [out] = r.json()["datasets"]
    assert out["status"] == "ok" and out["rows"] == 48
    assert out["snapshots"][0]["taken_at"] == d["snapshots"][0]["taken_at"]
    assert "server closed the connection" in out["snapshots"][0]["error"]


# --- suggest --------------------------------------------------------------------------------------------------


def test_suggest_ranks_keys_on_row_samples(client, wid_with_sample_and_workbook):
    wid = wid_with_sample_and_workbook
    r = client.post(f"/api/workspaces/{wid}/datasets/suggest", json={"left": ORDERS, "right": CUSTOMERS})
    assert r.status_code == 200, r.text
    first = r.json()["suggestions"][0]
    assert (first["left"], first["right"]) == ("customer_id", "customer_id")
    assert r.json()["summarize"] is None  # an id-keyed lookup needs no summary

    r = client.post(f"/api/workspaces/{wid}/datasets/suggest", json={"left": ORDERS, "right": TARGETS})
    assert r.status_code == 200, r.text
    top = r.json()["suggestions"][:2]
    assert any(s["left"] == "order_date" and s["right"] == "month" and s["left_bucket"] == "month" for s in top), top
    hint = r.json()["summarize"]
    assert hint["side"] == "left" and {"column": "order_date", "bucket": "month"} in hint["by"]


def test_suggest_reads_datasets_and_rejects_unknown_tables(client, wid_with_dataset):
    wid, d = wid_with_dataset
    r = client.post(f"/api/workspaces/{wid}/datasets/suggest", json={"left": {"dataset": d["id"]}, "right": TARGETS})
    assert r.status_code == 200, r.text
    assert any(s["left"] == "order_date_month" and s["right"] == "month" for s in r.json()["suggestions"])
    r = client.post(f"/api/workspaces/{wid}/datasets/suggest",
                    json={"left": {"source": DB, "table": "ghost"}, "right": TARGETS})
    assert r.status_code == 422 and r.json()["detail"] == ["Missing input: ghost"]
    r = client.post(f"/api/workspaces/{wid}/datasets/suggest", json={"left": ORDERS})
    assert r.status_code == 422 and all(isinstance(m, str) for m in r.json()["detail"])


# --- removing a source a dataset uses -------------------------------------------------------------------------


def test_remove_used_source_requires_force_and_breaks_dataset(client, wid_with_dataset, changed):
    wid, d = wid_with_dataset
    r = client.delete(f"/api/workspaces/{wid}/sources/{DB}")
    assert r.status_code == 409
    assert r.json() == {"detail": "Used by orders + targets.", "used_by": ["orders + targets"]}
    assert DB in _sources(client, wid) and changed == []
    assert client.delete(f"/api/workspaces/{wid}/sources/{DB}?force=true").status_code == 204
    assert DB not in _sources(client, wid) and changed == [wid]
    [out] = _datasets(client, wid)
    assert out["status"] == "broken" and "Missing input" in out["problem"] and out["rows"] is None
    assert _sources(client, wid)["combined"]["tables"] == []  # nothing can query a broken dataset


def test_remove_unused_source_needs_no_force(client, wid_with_dataset):
    wid, _ = wid_with_dataset
    body = {"name": "shop", "config": {"engine": "sqlite", "database": str(SAMPLE_OUT / "retail.db")}}
    assert client.post(f"/api/workspaces/{wid}/connections", json=body).status_code == 200
    assert client.delete(f"/api/workspaces/{wid}/sources/shop").status_code == 204


def test_used_by_names_every_dataset(client, wid_with_dataset):
    wid, d = wid_with_dataset
    _create(client, wid, RECIPE_ORDERS_JOIN_CUSTOMERS)
    chained = {"name": "chained", "kind": "stack", "inputs": [{"ref": {"dataset": d["id"]}}, {"ref": TARGETS}]}
    _create(client, wid, chained)
    r = client.delete(f"/api/workspaces/{wid}/sources/{DB}")
    assert r.status_code == 409
    assert sorted(r.json()["used_by"]) == ["chained", "orders + customers", "orders + targets"]
    assert r.json()["detail"].startswith("Used by ") and r.json()["detail"].endswith(".")
    assert " and " in r.json()["detail"]


def test_combined_source_cannot_be_removed(client, wid_with_dataset):
    wid, _ = wid_with_dataset
    r = client.delete(f"/api/workspaces/{wid}/sources/combined")
    assert r.status_code == 409 and "combined" in _sources(client, wid)
    body = {"name": "combined", "config": {"engine": "sqlite", "database": str(SAMPLE_OUT / "retail.db")}}
    r = client.post(f"/api/workspaces/{wid}/connections", json=body)
    assert r.status_code == 409 and "reserved" in r.json()["detail"]


def test_files_cannot_be_removed_while_datasets_live_in_them(client, wid_with_dataset):
    wid, d = wid_with_dataset
    _create(client, wid, RECIPE_ORDERS_JOIN_CUSTOMERS)  # reads only the database, but its view is in the DuckDB
    for url in (f"/api/workspaces/{wid}/sources/files", f"/api/workspaces/{wid}/sources/files?force=true"):
        r = client.delete(url)
        assert r.status_code == 409 and r.json()["used_by"] == ["orders + targets", "orders + customers"]
        assert r.json()["detail"].endswith("Delete those combined datasets first.")
    assert {x["status"] for x in _datasets(client, wid)} == {"ok"} and "files" in _sources(client, wid)
    for x in _datasets(client, wid):
        assert client.delete(f"/api/workspaces/{wid}/datasets/{x['id']}").status_code == 204
    assert client.delete(f"/api/workspaces/{wid}/sources/files").status_code == 204
    assert set(_sources(client, wid)) == {DB}  # nothing left reading the closed connection


# --- restart and duplicate -------------------------------------------------------------------------------------


def _restart(settings) -> TestClient:
    return TestClient(create_app(settings))


def test_restart_restores_dataset(settings):
    with _restart(settings) as c:
        wid = _setup(c)
        d = _create(c, wid)
    with _restart(settings) as c:
        [out] = _datasets(c, wid)
        assert (out["id"], out["status"], out["rows"]) == (d["id"], "ok", 48)
        assert out["snapshots"][0]["taken_at"] == d["snapshots"][0]["taken_at"]  # snapshot age kept
        tables = {t["name"]: t["row_count"] for t in _sources(c, wid)["combined"]["tables"]}
        assert tables == {SLUG: 48}
        s = c.app.state.sessions.get(wid)
        assert len(s.get_source("combined").query(f'SELECT * FROM "{SLUG}"')) == 48


def test_restart_with_unavailable_source_keeps_snapshot_and_says_why(settings):
    with _restart(settings) as c:
        wid = _setup(c)
        d = _create(c, wid)
        store = c.app.state.store
    store.put_source(wid, DB, UNREACHABLE)  # the database is down when the app starts again
    with _restart(settings) as c:
        srcs = _sources(c, wid)
        reason = srcs[DB]["error"]
        assert srcs[DB]["status"] == "unavailable" and reason
        [out] = _datasets(c, wid)
        assert out["status"] == "ok" and out["rows"] == 48  # the snapshot still answers
        s = c.app.state.sessions.get(wid)
        assert len(s.get_source("combined").query(f'SELECT * FROM "{SLUG}"')) == 48
        [out] = c.post(f"/api/workspaces/{wid}/datasets/{d['id']}/refresh").json()["datasets"]
        assert out["status"] == "ok" and out["snapshots"][0]["error"] == reason
        assert c.get(f"/api/workspaces/{wid}/briefing").status_code == 200
    store.delete_snapshot(wid, d["snapshots"][0]["key"])  # and now the copy is gone too
    with _restart(settings) as c:
        [out] = _datasets(c, wid)
        assert out["status"] == "broken" and out["problem"] == reason
        assert c.get(f"/api/workspaces/{wid}/schema").status_code == 200


def test_restart_after_source_removed_from_store_is_broken(settings):
    with _restart(settings) as c:
        wid = _setup(c)
        _create(c, wid)
        store = c.app.state.store
    store.delete_source(wid, DB)
    with _restart(settings) as c:
        [out] = _datasets(c, wid)
        assert out["status"] == "broken" and out["problem"] == "Missing input: orders"
        assert DB not in _sources(c, wid)


def test_duplicate_copies_datasets(client, wid_with_dataset):
    wid, d = wid_with_dataset
    layout = {"positions": {f"{DB}.orders": [10, 20]}}
    assert client.put(f"/api/workspaces/{wid}/datamap/layout", json=layout).status_code == 204
    r = client.post(f"/api/workspaces/{wid}/duplicate")
    assert r.status_code == 200, r.text
    copy = r.json()["id"]
    [out] = _datasets(client, copy)
    assert (out["id"], out["name"], out["status"], out["rows"]) == (d["id"], d["name"], "ok", 48)
    assert {t["name"] for t in _sources(client, copy)["combined"]["tables"]} == {SLUG}
    assert client.get(f"/api/workspaces/{copy}/datamap").json()["layout"] == layout
    # the copy is independent: deleting there leaves the original alone
    assert client.delete(f"/api/workspaces/{copy}/datasets/{d['id']}").status_code == 204
    assert [x["id"] for x in _datasets(client, wid)] == [d["id"]]
    assert client.delete(f"/api/workspaces/{copy}").status_code == 204
    assert client.app.state.store.get_pref(f"datamap:{copy}") is None  # its layout goes with it


# --- data map ---------------------------------------------------------------------------------------------------


def _cards(m: dict) -> dict[str, dict]:
    return {f"{c['source']}.{c['table']}": c for c in m["cards"]}


def test_datamap_shape(client, wid_with_dataset):
    wid, d = wid_with_dataset
    r = client.get(f"/api/workspaces/{wid}/datamap")
    assert r.status_code == 200, r.text
    m = r.json()
    cards = _cards(m)
    orders, targets, combined = cards[f"{DB}.orders"], cards["files.retail_workbook__targets"], cards[f"combined.{SLUG}"]
    assert (orders["kind"], orders["dialect"], orders["status"], orders["dataset_id"]) == ("database", "sqlite", "ok", None)
    assert orders["snapshot"]["key"] == d["snapshots"][0]["key"] and orders["rows"] == 71_630
    assert cards["files.orders"]["snapshot"] is None and cards["files.orders"]["kind"] == "file"
    assert targets["kind"] == "file" and targets["rows"] == 48
    cols = {c["name"]: c for c in orders["columns"]}
    assert cols["customer_id"]["key_like"] and cols["order_date"]["key_like"] and cols["region"]["key_like"]
    assert cols["revenue"]["type"] == "number"
    assert {c["name"]: c["type"] for c in cards["files.orders"]["columns"]}["order_date"] == "date"
    assert not cols["revenue"]["key_like"]
    assert (combined["kind"], combined["dataset_id"], combined["status"], combined["rows"], combined["name"]) == (
        "combined", d["id"], "ok", 48, "orders + targets")
    assert [c["name"] for c in combined["columns"]] == ["order_date_month", "region", "revenue", "revenue_target"]
    assert not any(k.startswith("combined.") and k != f"combined.{SLUG}" for k in cards)

    links = [lk for lk in m["links"] if lk["dataset_id"] == d["id"]]
    inputs = {(lk["from"]["source"], lk["from"]["table"]) for lk in links if lk["kind"] == "input"}
    assert inputs == {(DB, "orders"), ("files", "retail_workbook__targets")}
    assert all(lk["to"] == {"source": "combined", "table": SLUG, "column": None, "key": None}
               for lk in links if lk["kind"] == "input")
    keys = [lk for lk in links if lk["kind"] == "key"]
    assert [(k["from"]["column"], k["to"]["column"]) for k in keys] == [("order_date", "month"), ("region", "region")]
    assert keys[0]["from"]["key"] == "order_date_month" and keys[0]["to"]["table"] == "retail_workbook__targets"
    assert m["layout"] == {"positions": {}}


def test_datamap_shows_broken_and_unavailable(client, wid_with_dataset):
    wid, d = wid_with_dataset
    s = client.app.state.sessions.get(wid)
    s.sources.pop(DB).close()
    s.unavailable[DB] = "Could not connect."
    m = client.get(f"/api/workspaces/{wid}/datamap").json()
    cards = _cards(m)
    orders = cards[f"{DB}.orders"]  # a table of an unavailable source still shows, from what the datasets know
    assert orders["status"] == "unavailable" and orders["snapshot"] is not None
    assert {c["name"] for c in orders["columns"]} >= {"order_date", "region", "revenue"}
    assert cards[f"combined.{SLUG}"]["status"] == "ok"
    assert client.delete(f"/api/workspaces/{wid}/sources/{DB}?force=true").status_code == 204
    m = client.get(f"/api/workspaces/{wid}/datamap").json()
    cards = _cards(m)
    assert cards[f"combined.{SLUG}"]["status"] == "broken" and cards[f"combined.{SLUG}"]["problem"]
    assert f"{DB}.orders" not in cards
    assert all((lk["from"]["source"], lk["from"]["table"]) != (DB, "orders") for lk in m["links"])


def test_datamap_layout_roundtrip_and_validation(client, wid_with_sample_and_workbook):
    wid = wid_with_sample_and_workbook
    assert client.get(f"/api/workspaces/{wid}/datamap").json()["layout"] == {"positions": {}}
    body = {"positions": {"files.orders": [12.5, 40], f"{DB}.customers": [300, 0]}}
    assert client.put(f"/api/workspaces/{wid}/datamap/layout", json=body).status_code == 204
    assert client.get(f"/api/workspaces/{wid}/datamap").json()["layout"] == body
    for bad in ({"positions": {"x": [1]}}, {"positions": {"x": [1, 2, 3]}}, {"positions": {"x": ["a", 2]}},
                {"positions": {"x" * 600: [1, 2]}}, {"positions": {f"t{i}": [i, i] for i in range(2001)}},
                {"positions": {"x": [1, 2]}, "zoom": 2}):
        assert client.put(f"/api/workspaces/{wid}/datamap/layout", json=bad).status_code == 422, bad
    huge = client.put(f"/api/workspaces/{wid}/datamap/layout", content='{"positions": {"x": [1e400, 2]}}',
                      headers={"content-type": "application/json"})
    assert huge.status_code == 422  # infinity can't be stored as JSON
    assert client.get(f"/api/workspaces/{wid}/datamap").json()["layout"] == body


def test_rename_keeps_the_map_position(client, wid_with_dataset):
    wid, d = wid_with_dataset
    other = f"{DB}.orders"
    layout = {"positions": {f"combined.{SLUG}": [40, 60], other: [1, 2]}}
    assert client.put(f"/api/workspaces/{wid}/datamap/layout", json=layout).status_code == 204
    r = client.put(f"/api/workspaces/{wid}/datasets/{d['id']}", json={**d["recipe"], "name": "Monthly targets"})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/workspaces/{wid}/datamap").json()["layout"] == {
        "positions": {"combined.monthly_targets": [40, 60], other: [1, 2]}}


def test_datamap_of_an_empty_workspace(client):
    wid = client.post("/api/workspaces", json={"name": "Empty"}).json()["id"]
    assert client.get(f"/api/workspaces/{wid}/datamap").json() == {"cards": [], "links": [], "layout": {"positions": {}}}


# --- the kernel reaches combined datasets ----------------------------------------------------------------------


@pytest.fixture
def live_app_with_dataset(live_app):
    app, base = live_app
    with httpx.Client(base_url=base, timeout=60) as c:
        wid = c.post("/api/workspaces", json={"name": "Live"}).json()["id"]
        assert c.post(f"/api/workspaces/{wid}/samples/retail").status_code == 200
        with open(SAMPLE_OUT / "retail_workbook.xlsx", "rb") as f:
            assert c.post(f"/api/workspaces/{wid}/files", files={"file": ("retail_workbook.xlsx", f)}).status_code == 200
        assert c.post(f"/api/workspaces/{wid}/datasets", json=RECIPE_ORDERS_SUMMED_JOIN_TARGETS).status_code == 201
    return app, base, wid


def test_internal_sql_reaches_combined(live_app_with_dataset):
    app, base, wid = live_app_with_dataset
    token = app.state.sessions.peek(wid).internal_token
    r = httpx.post(f"{base}/internal/sessions/{wid}/sql", headers={"x-adsci-token": token},
                   json={"query": f'SELECT region, sum(revenue) AS revenue FROM "{SLUG}" GROUP BY region',
                         "source": "combined"})
    assert r.status_code == 200, r.text
    df = pd.read_parquet(io.BytesIO(r.content))
    assert len(df) == 4 and df["region"].is_unique and df["revenue"].sum() > 0  # 12 months x 4 regions
    r = httpx.post(f"{base}/internal/sessions/{wid}/sql", headers={"x-adsci-token": token},
                   json={"query": f'DELETE FROM "{SLUG}"', "source": "combined"})
    assert r.status_code == 400


def test_stray_errors_are_409_not_500(client, wid_with_dataset):
    wid, d = wid_with_dataset
    svc = client.app.state.sessions.get(wid).combine

    def gone(*a, **k):
        raise KeyError("retail_sqlite")

    svc.list = gone
    r = client.get(f"/api/workspaces/{wid}/datasets")
    assert r.status_code == 409 and r.json()["detail"] == "Missing input: retail_sqlite"
    svc.refresh = gone  # a KeyError that isn't about the dataset asked for is not a 404
    assert client.post(f"/api/workspaces/{wid}/datasets/{d['id']}/refresh").status_code == 409

    def bad(*a, **k):
        raise ValueError("Something didn't fit.\nSELECT secret FROM t")

    svc.list = bad
    r = client.get(f"/api/workspaces/{wid}/datasets")
    assert r.status_code == 409 and r.json()["detail"] == "Something didn't fit."


def test_tsql_samples_shuffle_per_row(client, wid_with_dataset):
    wid, _ = wid_with_dataset
    s = client.app.state.sessions.get(wid)
    src = s.sources[DB]
    seen: list[str] = []

    def spy(sql, limit=None):
        seen.append(sql)
        return pd.DataFrame({"order_id": [1, 2]})

    src.query = spy
    src.dialect = "tsql"
    try:
        s.combine.sample(TableRef(**ORDERS))
    finally:
        src.dialect = "sqlite"
    assert "ORDER BY NEWID()" in seen[0] and "RAND()" not in seen[0]


# --- column types, breaking edits, sources coming back (final review I1, I2, M1, M8) ------------------------------


def test_column_types_route_uses_the_recipe_catalog(client, wid_with_sample_and_workbook):
    wid = wid_with_sample_and_workbook
    dtype = {c["name"]: c["dtype"] for t in _sources(client, wid)[DB]["tables"] if t["name"] == "orders" for c in t["columns"]}
    assert dtype["order_date"].upper() == "TEXT"
    r = client.post(f"/api/workspaces/{wid}/datasets/columns", json={"ref": ORDERS})
    assert r.status_code == 200, r.text
    cols = {c["name"]: c["type"] for c in r.json()["columns"]}
    assert cols["order_date"] == "date" and list(cols) == list(dtype)
    r = client.post(f"/api/workspaces/{wid}/datasets/columns", json={"ref": {"source": DB, "table": "ghost"}})
    assert r.status_code == 422 and r.json()["detail"] == ["Missing input: ghost"]


def test_breaking_edit_needs_confirm(client, wid_with_dataset):
    wid, d = wid_with_dataset
    reader = {"name": "big months", "kind": "stack", "inputs": [
        {"ref": {"dataset": d["id"]}, "filter": [{"column": "revenue", "op": ">", "value": 0}]}, {"ref": TARGETS}]}
    _create(client, wid, reader)
    mean = {**RECIPE_ORDERS_SUMMED_JOIN_TARGETS, "inputs": [
        {**RECIPE_ORDERS_SUMMED_JOIN_TARGETS["inputs"][0], "summarize": {
            "by": [{"column": "order_date", "bucket": "month"}, {"column": "region"}],
            "measures": [{"column": "revenue", "agg": "mean"}]}},
        RECIPE_ORDERS_SUMMED_JOIN_TARGETS["inputs"][1]]}
    p = client.post(f"/api/workspaces/{wid}/datasets/preview?id={d['id']}", json=mean).json()
    assert (p["removed_columns"], p["added_columns"], p["breaks"]) == (["revenue"], ["revenue_mean"], ["big months"])
    r = client.put(f"/api/workspaces/{wid}/datasets/{d['id']}", json=mean)
    assert r.status_code == 409
    assert r.json() == {"detail": '"big months" reads revenue, which this edit removes. Save anyway to leave it Broken.',
                        "breaks": ["big months"], "removed_columns": ["revenue"]}
    r = client.put(f"/api/workspaces/{wid}/datasets/{d['id']}?confirm_breaking=true", json=mean)
    assert r.status_code == 200, r.text
    out = {x["name"]: (x["status"], x["problem"]) for x in _datasets(client, wid)}
    assert out["big months"] == ("broken", "Missing column revenue from orders + targets.")


def test_source_added_again_brings_its_datasets_back(client, wid_with_dataset):
    wid, d = wid_with_dataset
    path = client.app.state.sessions.get(wid).sources[DB].cfg.database
    assert client.delete(f"/api/workspaces/{wid}/sources/{DB}?force=true").status_code == 204
    assert _datasets(client, wid)[0]["status"] == "broken"
    body = {"name": DB, "config": {"engine": "sqlite", "database": path}}
    assert client.post(f"/api/workspaces/{wid}/connections", json=body).status_code == 200
    [out] = _datasets(client, wid)
    assert (out["status"], out["rows"]) == ("ok", 48)
    assert {t["name"] for t in _sources(client, wid)["combined"]["tables"]} == {SLUG}


def test_reupload_recounts_datasets(client, wid_with_sample_and_workbook):
    wid = wid_with_sample_and_workbook
    upload = lambda df: client.post(f"/api/workspaces/{wid}/files",  # noqa: E731
                                    files={"file": ("sales.csv", df.to_csv(index=False).encode())})
    assert upload(pd.DataFrame({"region": ["West", "East"], "units": [1, 2]})).status_code == 200
    sales = {"source": "files", "table": "sales"}
    _create(client, wid, {"name": "sales twice", "kind": "stack", "inputs": [{"ref": sales}, {"ref": sales}]})
    assert upload(pd.DataFrame({"region": ["West"] * 4, "units": range(4)})).status_code == 200
    assert [x["rows"] for x in _datasets(client, wid)] == [8]
    assert {t["name"]: t["row_count"] for t in _sources(client, wid)["combined"]["tables"]} == {"sales_twice": 8}


def test_notebook_setup_notes_snapshot_times(client, wid_with_dataset):
    import nbformat

    wid, d = wid_with_dataset
    nb = nbformat.reads(client.get(f"/api/workspaces/{wid}/export/notebook").text, as_version=4)
    setup = nb.cells[1].source
    taken = datetime.fromisoformat(d["snapshots"][0]["taken_at"]).strftime("%Y-%m-%d %H:%M UTC")
    assert f'# combined."{SLUG}" (orders + targets) reads a database snapshot taken {taken}.' in setup
    assert "Refresh them in the app for newer data." in setup

from .test_insights_exports import _ask, _session


def test_context_starts_empty_and_round_trips(client):
    sid = client.post("/api/workspaces").json()["id"]
    c = client.get(f"/api/workspaces/{sid}/context").json()
    assert c["about"] == "" and c["metrics"] == [] and c["verified"] == []
    body = {
        "about": "A retailer.",
        "rules": ["Exclude cancelled orders.", ""],
        "metrics": [{"name": "Net revenue", "definition": "Revenue minus refunds.", "sql": "sum(revenue)",
                     "source": "files", "unit": "USD"}],
        "columns": [{"source": "files", "table": "orders", "column": "region", "description": "Sales region."}],
    }
    saved = client.put(f"/api/workspaces/{sid}/context", json=body).json()
    assert saved["rules"] == ["Exclude cancelled orders."] and saved["updated_at"]
    assert saved["metrics"][0]["id"]
    got = client.get(f"/api/workspaces/{sid}/context").json()
    assert got["metrics"][0]["name"] == "Net revenue" and got["columns"][0]["description"] == "Sales region."


def test_duplicate_metric_names_are_refused(client):
    sid = client.post("/api/workspaces").json()["id"]
    r = client.put(f"/api/workspaces/{sid}/context", json={"metrics": [
        {"name": "A", "definition": "x"}, {"name": "a", "definition": "y"}]})
    assert r.status_code == 422


def test_context_survives_a_restart(client):
    sid = client.post("/api/workspaces").json()["id"]
    client.put(f"/api/workspaces/{sid}/context", json={"about": "Kept."})
    client.app.state.sessions.close(sid)  # drop the cached session: the next read rebuilds it from the store
    assert client.get(f"/api/workspaces/{sid}/context").json()["about"] == "Kept."


def test_verify_an_answer_keeps_its_queries_and_put_keeps_verified(client):
    sid = _session(client)
    events = _ask(client, sid)
    qid = next(e for e in events if e.get("type") == "done")["question_id"]
    c = client.post(f"/api/workspaces/{sid}/context/verified", json={"question_id": qid}).json()
    v = c["verified"][0]
    assert v["question"] == "How are orders spread by region?" and v["question_id"] == qid
    assert v["queries"][0]["source"] == "files" and "group by" in v["queries"][0]["sql"]
    again = client.post(f"/api/workspaces/{sid}/context/verified", json={"question_id": qid}).json()
    assert len(again["verified"]) == 1  # saving twice changes nothing
    after_edit = client.put(f"/api/workspaces/{sid}/context", json={"about": "x"}).json()
    assert len(after_edit["verified"]) == 1
    gone = client.delete(f"/api/workspaces/{sid}/context/verified/{v['id']}").json()
    assert gone["verified"] == []
    assert client.delete(f"/api/workspaces/{sid}/context/verified/{v['id']}").status_code == 404


def test_verify_an_unknown_question_is_404(client):
    sid = client.post("/api/workspaces").json()["id"]
    assert client.post(f"/api/workspaces/{sid}/context/verified", json={"question_id": "nope"}).status_code == 404


def test_draft_describes_a_tables_columns(client):
    sid = _session(client)
    d = client.post(f"/api/workspaces/{sid}/context/draft", json={"source": "files", "table": "orders"}).json()
    assert d["columns"]["order_id"].startswith("Identifier")
    assert d["columns"]["order_date"].startswith("Date, 2023-01-01")
    assert d["columns"]["revenue"].startswith("Number,")
    assert client.post(f"/api/workspaces/{sid}/context/draft",
                       json={"source": "files", "table": "nope"}).status_code == 404
    assert client.post(f"/api/workspaces/{sid}/context/draft",
                       json={"source": "nope", "table": "orders"}).status_code == 404


def test_duplicate_copies_the_context(client):
    sid = client.post("/api/workspaces").json()["id"]
    client.put(f"/api/workspaces/{sid}/context", json={"about": "Copied."})
    copy = client.post(f"/api/workspaces/{sid}/duplicate").json()["id"]
    assert client.get(f"/api/workspaces/{copy}/context").json()["about"] == "Copied."

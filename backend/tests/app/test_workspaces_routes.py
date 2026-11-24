def test_first_launch_creates_my_workspace(client):
    ws = client.get("/api/workspaces").json()["workspaces"]
    assert [w["name"] for w in ws] == ["My workspace"]
    assert set(ws[0]) == {"id", "name", "created_at", "updated_at", "model_key"}
    assert len(client.get("/api/workspaces").json()["workspaces"]) == 1


def test_create_rename_duplicate_delete(client):
    w = client.post("/api/workspaces", json={"name": "Retail"}).json()
    client.post(f"/api/workspaces/{w['id']}/samples/retail")
    assert client.patch(f"/api/workspaces/{w['id']}", json={"name": "Retail 25"}).json()["name"] == "Retail 25"
    d = client.post(f"/api/workspaces/{w['id']}/duplicate").json()
    assert d["name"] == "Retail 25 copy"
    tables = client.get(f"/api/workspaces/{d['id']}/schema").json()["sources"]
    assert any(t["name"] == "orders" for s in tables for t in s["tables"])
    assert client.delete(f"/api/workspaces/{w['id']}").status_code == 204
    assert client.get(f"/api/workspaces/{w['id']}/schema").status_code == 404
    assert client.get(f"/api/workspaces/{d['id']}/schema").status_code == 200


def test_duplicate_names_get_suffix(client):
    client.post("/api/workspaces", json={"name": "A"})
    assert client.post("/api/workspaces", json={"name": "A"}).json()["name"] == "A 2"
    assert client.post("/api/workspaces", json={"name": "A"}).json()["name"] == "A 3"


def test_names_are_stripped_and_validated(client):
    assert client.post("/api/workspaces", json={"name": "  Spaced  "}).json()["name"] == "Spaced"
    assert client.post("/api/workspaces", json={"name": "   "}).status_code == 422
    assert client.post("/api/workspaces", json={"name": "x" * 81}).status_code == 422


def test_rename_to_clashing_name_gets_suffix_but_own_name_is_fine(client):
    a = client.post("/api/workspaces", json={"name": "A"}).json()
    b = client.post("/api/workspaces", json={"name": "B"}).json()
    assert client.patch(f"/api/workspaces/{a['id']}", json={"name": "A"}).json()["name"] == "A"
    assert client.patch(f"/api/workspaces/{b['id']}", json={"name": "A"}).json()["name"] == "A 2"


def test_patch_model_key_and_unchanged_when_omitted(client):
    w = client.post("/api/workspaces", json={"name": "M"}).json()
    assert w["model_key"] is None
    r = client.patch(f"/api/workspaces/{w['id']}", json={"model_key": "sonnet"}).json()
    assert r["model_key"] == "sonnet"
    r = client.patch(f"/api/workspaces/{w['id']}", json={"name": "M2"}).json()
    assert r["model_key"] == "sonnet" and r["name"] == "M2"


def test_unknown_workspace_404s(client):
    assert client.patch("/api/workspaces/nope", json={"name": "x"}).status_code == 404
    assert client.post("/api/workspaces/nope/duplicate").status_code == 404
    assert client.delete("/api/workspaces/nope").status_code == 404


def test_old_sessions_route_is_gone(client):
    assert client.post("/api/sessions").status_code in (404, 405)


def test_removing_a_source_deletes_its_stored_config(client):
    w = client.post("/api/workspaces", json={"name": "S"}).json()
    body = {"name": "shop", "config": {"engine": "sqlite", "database": ":memory:"}}
    assert client.post(f"/api/workspaces/{w['id']}/connections", json=body).status_code == 200
    store = client.app.state.store
    assert [n for n, _ in store.sources(w["id"])] == ["shop"]
    d = client.post(f"/api/workspaces/{w['id']}/duplicate").json()
    assert [n for n, _ in store.sources(d["id"])] == ["shop"]
    assert client.delete(f"/api/workspaces/{w['id']}/sources/shop").status_code == 204
    assert store.sources(w["id"]) == []


def test_workspace_dir_lives_under_workspaces(client, settings):
    w = client.post("/api/workspaces", json={"name": "D"}).json()
    assert (settings.data_dir / "workspaces" / w["id"]).is_dir()
    client.delete(f"/api/workspaces/{w['id']}")
    assert not (settings.data_dir / "workspaces" / w["id"]).exists()


def test_session_name_and_kernel_is_new(client):
    w = client.post("/api/workspaces", json={"name": "K"}).json()
    s = client.app.state.sessions.get(w["id"])
    assert s.name == "K" and s.unavailable == {} and s.kernel_is_new is False
    s.questions.append(object())
    assert s.kernel_is_new is True
    s.kernel = object()
    assert s.kernel_is_new is False


def test_duplicate_carries_the_sample_database_into_its_own_folder(client, settings):
    w = client.post("/api/workspaces", json={"name": "R"}).json()
    client.post(f"/api/workspaces/{w['id']}/samples/retail")
    d = client.post(f"/api/workspaces/{w['id']}/duplicate").json()
    [(name, cfg)] = [x for x in client.app.state.store.sources(d["id"]) if x[0] == "retail_sqlite"]
    assert cfg.database == str(settings.data_dir / "workspaces" / d["id"] / "retail.db")
    sources = {s["name"]: s for s in client.get(f"/api/workspaces/{d['id']}/schema").json()["sources"]}
    assert {t["name"] for t in sources["retail_sqlite"]["tables"]} >= {"customers"}
    client.delete(f"/api/workspaces/{w['id']}")
    assert client.get(f"/api/workspaces/{d['id']}/schema").status_code == 200

import asyncio
import socket
import sqlite3
import time
from urllib.parse import urlsplit

import httpx
import nbformat
from fastapi.testclient import TestClient
from starlette.requests import Request

from adsci.app.main import create_app
from adsci.app.routes.chat import AskBody, ask

from .conftest import MODEL
from .test_chat_route import parse_sse


def install_fake(app, fake):
    async def resolve(key):
        return fake, MODEL

    app.state.models.resolve = resolve


def sse_events(client, url, body):
    return parse_sse(client.post(url, json=body).text)


async def post_ask(base, wid, question="q?"):
    async with httpx.AsyncClient(base_url=base, timeout=30) as c:
        r = await c.post(f"/api/workspaces/{wid}/ask", json={"question": question})
        return r.status_code


async def open_ask_and_close_immediately(base, wid):
    """Send an ask and hang up before reading any of the response."""
    u = urlsplit(base)
    body = b'{"question": "q?"}'
    req = (f"POST /api/workspaces/{wid}/ask HTTP/1.1\r\nHost: {u.hostname}\r\nContent-Type: application/json\r\n"
           f"Content-Length: {len(body)}\r\n\r\n").encode() + body
    with socket.create_connection((u.hostname, u.port)) as sock:
        sock.sendall(req)


async def _wait_unlocked(app, wid, timeout=10.0):
    s = app.state.sessions.get(wid)
    deadline = time.monotonic() + timeout
    while s.lock.locked() and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    return not s.lock.locked()


# -- restart and restore ---------------------------------------------------------------------------


def test_restart_restores_everything(settings, sample_dir, fake_models):
    with TestClient(create_app(settings)) as c:
        install_fake(c.app, fake_models)
        wid = c.post("/api/workspaces", json={"name": "R"}).json()["id"]
        with open(sample_dir / "orders.csv", "rb") as f:
            c.post(f"/api/workspaces/{wid}/files", files={"file": ("orders.csv", f, "text/csv")})
        r = c.post(f"/api/workspaces/{wid}/connections",
                   json={"name": "lite", "config": {"engine": "sqlite", "database": str(sample_dir / "retail.db")}})
        assert r.status_code == 200
        events = sse_events(c, f"/api/workspaces/{wid}/ask", {"question": "How many orders?"})
        assert events[-1]["type"] == "done"
        c.post(f"/api/workspaces/{wid}/insights", json={"title": "T", "block": {"type": "text", "text": "x"}})
    with TestClient(create_app(settings)) as c2:
        sources = c2.get(f"/api/workspaces/{wid}/schema").json()["sources"]
        assert {"files", "lite"} <= {s["name"] for s in sources}
        assert all(s["status"] == "ok" for s in sources)
        qs = c2.get(f"/api/workspaces/{wid}/questions").json()["questions"]
        assert len(qs) == 1 and qs[0]["steps"][0]["source"] == "files"
        assert len(c2.get(f"/api/workspaces/{wid}/insights").json()["insights"]) == 1
        nb_text = c2.get(f"/api/workspaces/{wid}/export/notebook").text
        assert "How many orders?" in nb_text
        nb = nbformat.reads(nb_text, as_version=4)
        nbformat.validate(nb)
        assert any("select count(*) as n from orders" in cell.source and "source='files'" in cell.source
                   for cell in nb.cells)
        s = c2.app.state.sessions.get(wid)
        assert s.history[0].role == "user"
        assert any(m.provider_state == {"opaque": [1, 2]} for m in s.history)
        assert s.kernel_is_new


def test_unreachable_db_restores_as_unavailable(settings, tmp_path):
    db = tmp_path / "gone.db"
    sqlite3.connect(db).close()
    with TestClient(create_app(settings)) as c:
        wid = c.get("/api/workspaces").json()["workspaces"][0]["id"]
        r = c.post(f"/api/workspaces/{wid}/connections",
                   json={"name": "gone", "config": {"engine": "sqlite", "database": str(db)}})
        assert r.status_code == 200
    db.unlink()
    with TestClient(create_app(settings)) as c2:
        [src] = [s for s in c2.get(f"/api/workspaces/{wid}/schema").json()["sources"] if s["name"] == "gone"]
        assert src["status"] == "unavailable" and src["error"]
        assert src["kind"] == "database" and src["tables"] == []
        assert not db.exists()  # restoring never creates the missing file


def test_reconnect_moves_source_out_of_unavailable(settings, tmp_path):
    db = tmp_path / "flaky.db"
    sqlite3.connect(db).execute("create table t(a int)").connection.commit()
    with TestClient(create_app(settings)) as c:
        wid = c.post("/api/workspaces", json={"name": "Re"}).json()["id"]
        c.post(f"/api/workspaces/{wid}/connections",
               json={"name": "flaky", "config": {"engine": "sqlite", "database": str(db)}})
    db.rename(tmp_path / "away.db")
    with TestClient(create_app(settings)) as c2:
        url = f"/api/workspaces/{wid}/sources/flaky/reconnect"
        failed = c2.post(url, json={})
        assert failed.status_code == 400 and failed.json()["detail"]
        assert c2.app.state.sessions.get(wid).unavailable.keys() == {"flaky"}
        (tmp_path / "away.db").rename(db)
        ok = c2.post(url, json={"password": None})
        assert ok.status_code == 200
        s = c2.app.state.sessions.get(wid)
        assert "flaky" in s.sources and s.unavailable == {}
        [src] = [x for x in c2.get(f"/api/workspaces/{wid}/schema").json()["sources"] if x["name"] == "flaky"]
        assert src["status"] == "ok" and [t["name"] for t in src["tables"]] == ["t"]
        assert c2.post(f"/api/workspaces/{wid}/sources/nope/reconnect", json={}).status_code == 404


def test_unavailable_source_can_be_removed(settings, tmp_path):
    db = tmp_path / "gone.db"
    sqlite3.connect(db).close()
    with TestClient(create_app(settings)) as c:
        wid = c.post("/api/workspaces", json={"name": "Rm"}).json()["id"]
        c.post(f"/api/workspaces/{wid}/connections", json={"name": "gone", "config": {"engine": "sqlite",
                                                                                       "database": str(db)}})
    db.unlink()
    with TestClient(create_app(settings)) as c2:
        assert c2.delete(f"/api/workspaces/{wid}/sources/gone").status_code == 204
        assert c2.app.state.store.sources(wid) == []
        assert all(s["name"] != "gone" for s in c2.get(f"/api/workspaces/{wid}/schema").json()["sources"])


def test_cache_miss_then_persist_keeps_stored_rows(client, sample_dir, fake_models):
    install_fake(client.app, fake_models)
    mgr, store = client.app.state.sessions, client.app.state.store
    wid = client.post("/api/workspaces", json={"name": "Keep"}).json()["id"]
    with open(sample_dir / "orders.csv", "rb") as f:
        client.post(f"/api/workspaces/{wid}/files", files={"file": ("orders.csv", f, "text/csv")})
    sse_events(client, f"/api/workspaces/{wid}/ask", {"question": "How many orders?"})
    client.post(f"/api/workspaces/{wid}/insights", json={"title": "T", "block": {"type": "text", "text": "x"}})
    before = (store.load_messages(wid), store.questions(wid), store.insights(wid))
    assert all(before)
    mgr.close(wid)  # evict: the next get() rebuilds from the store
    mgr.persist(mgr.get(wid))
    assert (store.load_messages(wid), store.questions(wid), store.insights(wid)) == before


def test_question_writes_through(client, sample_dir, fake_models):
    install_fake(client.app, fake_models)
    store = client.app.state.store
    wid = client.post("/api/workspaces", json={"name": "Wt"}).json()["id"]
    with open(sample_dir / "orders.csv", "rb") as f:
        client.post(f"/api/workspaces/{wid}/files", files={"file": ("orders.csv", f, "text/csv")})
    sse_events(client, f"/api/workspaces/{wid}/ask", {"question": "How many orders?"})
    [q] = store.questions(wid)
    assert q["question"] == "How many orders?" and q["answer"] == "There are 71630 orders."
    msgs = store.load_messages(wid)
    assert msgs[0]["role"] == "user" and any(m.get("provider_state") == {"opaque": [1, 2]} for m in msgs)


# -- insights --------------------------------------------------------------------------------------


def test_reorder_insights(client, wid):
    ids = [client.post(f"/api/workspaces/{wid}/insights",
                       json={"title": t, "block": {"type": "text", "text": t}}).json()["id"] for t in "abc"]
    assert client.put(f"/api/workspaces/{wid}/insights/order", json={"ids": ids[::-1]}).status_code == 204
    assert [i["id"] for i in client.get(f"/api/workspaces/{wid}/insights").json()["insights"]] == ids[::-1]
    assert client.put(f"/api/workspaces/{wid}/insights/order", json={"ids": ids[:2]}).status_code == 422
    assert client.put(f"/api/workspaces/{wid}/insights/order",
                      json={"ids": [ids[0], ids[0], ids[1]]}).status_code == 422
    assert client.put(f"/api/workspaces/{wid}/insights/order",
                      json={"ids": [*ids[:2], "nope"]}).status_code == 422
    assert [i["id"] for i in client.app.state.store.insights(wid)] == ids[::-1]


def test_reorder_then_duplicate_keeps_order_after_restart(settings):
    with TestClient(create_app(settings)) as c:
        wid = c.post("/api/workspaces", json={"name": "Ord"}).json()["id"]
        ids = [c.post(f"/api/workspaces/{wid}/insights",
                      json={"title": t, "block": {"type": "text", "text": t}}).json()["id"] for t in "ABC"]
        assert c.put(f"/api/workspaces/{wid}/insights/order", json={"ids": ids[::-1]}).status_code == 204
        copy = c.post(f"/api/workspaces/{wid}/duplicate").json()["id"]
        titles = [i["title"] for i in c.get(f"/api/workspaces/{copy}/insights").json()["insights"]]
        assert titles == ["C", "B", "A"]
    with TestClient(create_app(settings)) as c2:
        for w in (wid, copy):
            titles = [i["title"] for i in c2.get(f"/api/workspaces/{w}/insights").json()["insights"]]
            assert titles == ["C", "B", "A"], w


def test_insight_changes_write_through(client, wid):
    store = client.app.state.store
    a = client.post(f"/api/workspaces/{wid}/insights", json={"title": "a", "block": {"type": "text", "text": "a"}})
    b = client.post(f"/api/workspaces/{wid}/insights", json={"title": "b", "block": {"type": "text", "text": "b"}})
    a, b = a.json()["id"], b.json()["id"]
    assert [i["id"] for i in store.insights(wid)] == [a, b]
    client.patch(f"/api/workspaces/{wid}/insights/{a}", json={"note": "n", "title": "A"})
    assert store.insights(wid)[0]["note"] == "n" and store.insights(wid)[0]["title"] == "A"
    client.delete(f"/api/workspaces/{wid}/insights/{a}")
    assert [i["id"] for i in store.insights(wid)] == [b]


# -- notebook --------------------------------------------------------------------------------------


def test_build_notebook_from_records(client, wid):
    from adsci.agent.orchestrator import QuestionRecord, StepRecord
    from adsci.exports.notebook import build_notebook

    s = client.app.state.sessions.get(wid)
    s.questions = [QuestionRecord(id="q1", question="Why?", model_id="m", answer="Because.", steps=[
        StepRecord(step_id="q1-1", tool="run_sql", code="select 1 as a", language="sql", source="files",
                   blocks=[{"type": "table", "columns": ["a"], "rows": [[1]], "total_rows": 1}]),
        StepRecord(step_id="q1-2", tool="run_python", code="print('hi')", language="python",
                   blocks=[{"type": "text", "text": "hi\n", "format": "plain"},
                           {"type": "chart", "figure": {"data": [], "layout": {}}, "title": None},
                           {"type": "image", "png_b64": "AAAA"},
                           {"type": "error", "message": "x"}]),
        StepRecord(step_id="q1-3", tool="describe", blocks=[{"type": "text", "text": "no code"}]),
    ])]
    nb = nbformat.reads(build_notebook(s), as_version=4)
    nbformat.validate(nb)
    body = nb.cells[2:]  # after the title and setup cells
    assert [c.cell_type for c in body] == ["markdown", "code", "code", "markdown"]
    assert body[0].source == "## Why?" and body[3].source == "Because."
    assert "sql('select 1 as a', source='files')" in body[1].source
    assert body[1].outputs[0]["data"]["text/plain"].startswith("a\n1")
    assert body[2].source == "print('hi')"
    assert [o["output_type"] for o in body[2].outputs] == ["stream", "display_data"]
    assert s.internal_token not in nb.cells[1].source and 'os.environ["ADSCI_TOKEN"]' in nb.cells[1].source


# -- ask lock --------------------------------------------------------------------------------------


async def test_concurrent_asks_one_409(live_app_with_slow_fake):
    app, base, wid = live_app_with_slow_fake
    statuses = await asyncio.gather(post_ask(base, wid), post_ask(base, wid))
    assert sorted(statuses) == [200, 409]


async def test_lock_released_after_disconnect(live_app_with_slow_fake):
    app, base, wid = live_app_with_slow_fake
    await open_ask_and_close_immediately(base, wid)
    # The hung-up ask may reach the server a moment after the socket closes, or be dropped before it takes the
    # lock, so a single check can pass before it starts and the next ask then meets it holding the lock (a 409).
    # What must hold is that the lock comes free: a new ask gets in within the deadline.
    deadline = time.monotonic() + 10
    status = None
    while time.monotonic() < deadline:
        assert await _wait_unlocked(app, wid)
        status = await post_ask(base, wid)
        if status == 200:
            break
        await asyncio.sleep(0.05)
    assert status == 200


def _request(app) -> Request:
    return Request({"type": "http", "app": app, "method": "POST", "path": "/", "headers": []})


async def test_background_releases_lock_when_stream_never_starts(client, wid):
    install_fake(client.app, None)
    s = client.app.state.sessions.get(wid)
    resp = await ask(_request(client.app), wid, AskBody(question="q?"))
    assert s.lock.locked()
    await resp.background()
    assert not s.lock.locked()
    await resp.background()  # a second call never releases someone else's lock
    assert not s.lock.locked()


async def test_stream_and_background_release_only_once(client, wid):
    async def resolve(key):
        raise RuntimeError("no model")

    client.app.state.models.resolve = resolve
    s = client.app.state.sessions.get(wid)
    resp = await ask(_request(client.app), wid, AskBody(question="q?"))
    events = [e async for e in resp.body_iterator]
    assert events[-1]["event"] == "error" and not s.lock.locked()
    await s.lock.acquire()  # someone else's ask
    await resp.background()
    assert s.lock.locked()  # the finished stream's background did not release it
    s.lock.release()


async def test_second_ask_409s_before_the_first_stream_starts(client, wid):
    from fastapi import HTTPException

    install_fake(client.app, None)
    first = await ask(_request(client.app), wid, AskBody(question="q?"))
    try:
        await ask(_request(client.app), wid, AskBody(question="q?"))
        raise AssertionError("expected 409")
    except HTTPException as e:
        assert e.status_code == 409
    finally:
        await first.background()


# -- unloadable stored rows are kept, never erased --------------------------------------------------

USER_Q = {"role": "user", "parts": [{"type": "text", "text": "Earlier question"}]}
ANSWER = {"role": "assistant", "parts": [{"type": "text", "text": "Earlier answer"}]}
BAD_MSG = {"role": "system", "parts": [{"type": "hologram"}]}  # a shape this version cannot load
LATER = {"role": "user", "parts": [{"type": "text", "text": "after the bad one"}]}


def test_invalid_message_keeps_valid_prefix_and_survives_a_new_question(client, sample_dir, fake_models, caplog):
    install_fake(client.app, fake_models)
    mgr, store = client.app.state.sessions, client.app.state.store
    wid = client.post("/api/workspaces", json={"name": "Bad msg"}).json()["id"]
    with open(sample_dir / "orders.csv", "rb") as f:
        client.post(f"/api/workspaces/{wid}/files", files={"file": ("orders.csv", f, "text/csv")})
    store.save_messages(wid, [USER_Q, ANSWER, BAD_MSG, LATER])
    mgr.close(wid)
    with caplog.at_level("WARNING", logger="adsci.app.sessions"):
        s = mgr.get(wid)
    assert [m.text for m in s.history] == ["Earlier question", "Earlier answer"]
    assert s.unloaded_messages == [BAD_MSG, LATER]
    assert any(wid in r.getMessage() and "seq 2" in r.getMessage() for r in caplog.records)

    events = sse_events(client, f"/api/workspaces/{wid}/ask", {"question": "How many orders?"})
    assert events[-1]["type"] == "done"
    stored = store.load_messages(wid)
    assert [m["parts"][0]["text"] for m in stored[:2]] == ["Earlier question", "Earlier answer"]
    assert stored[-2:] == [BAD_MSG, LATER]
    assert any(m["role"] == "user" and m["parts"][0].get("text") == "How many orders?" for m in stored)

    mgr.close(wid)  # reload: the raw rows are still left out and still kept
    s = mgr.get(wid)
    assert s.unloaded_messages == [BAD_MSG, LATER] and s.history[0].text == "Earlier question"
    mgr.persist(s)
    assert store.load_messages(wid)[-2:] == [BAD_MSG, LATER]


def test_invalid_message_never_leaves_a_dangling_tool_call(client):
    mgr, store = client.app.state.sessions, client.app.state.store
    wid = client.post("/api/workspaces", json={"name": "Dangle"}).json()["id"]
    call = {"role": "assistant", "parts": [{"type": "tool_call", "id": "c1", "name": "run_sql", "arguments": {}}]}
    rows = [USER_Q, ANSWER, LATER, call, BAD_MSG]
    store.save_messages(wid, rows)
    mgr.close(wid)
    s = mgr.get(wid)
    assert [m.text for m in s.history] == ["Earlier question", "Earlier answer"]
    assert s.unloaded_messages == rows[2:]


def test_invalid_insight_row_survives_reorder_and_edits(client, caplog):
    mgr, store = client.app.state.sessions, client.app.state.store
    wid = client.post("/api/workspaces", json={"name": "Bad ins"}).json()["id"]
    ids = [client.post(f"/api/workspaces/{wid}/insights",
                       json={"title": t, "block": {"type": "text", "text": t}}).json()["id"] for t in "ab"]
    good = store.insights(wid)
    bad = {"id": "bad1", "title": "From the future", "block": {"type": "hologram"}}
    store.save_insights(wid, [good[0], bad, good[1]])
    mgr.close(wid)
    with caplog.at_level("WARNING", logger="adsci.app.sessions"):
        s = mgr.get(wid)
    assert [i.id for i in s.insights] == ids and s.unloaded_insights == [bad]
    assert any(wid in r.getMessage() and "bad1" in r.getMessage() for r in caplog.records)
    assert [i["id"] for i in client.get(f"/api/workspaces/{wid}/insights").json()["insights"]] == ids

    assert client.put(f"/api/workspaces/{wid}/insights/order", json={"ids": ids[::-1]}).status_code == 204
    assert [i["id"] for i in store.insights(wid)] == [*ids[::-1], "bad1"] and store.insights(wid)[-1] == bad
    client.patch(f"/api/workspaces/{wid}/insights/{ids[0]}", json={"note": "n"})
    client.delete(f"/api/workspaces/{wid}/insights/{ids[1]}")
    client.post(f"/api/workspaces/{wid}/insights", json={"title": "c", "block": {"type": "text", "text": "c"}})
    assert bad in store.insights(wid)
    mgr.persist(mgr.get(wid))
    assert bad in store.insights(wid)


def test_invalid_question_row_is_logged_and_left_in_store(client, caplog):
    mgr, store = client.app.state.sessions, client.app.state.store
    wid = client.post("/api/workspaces", json={"name": "Bad q"}).json()["id"]
    store.put_question(wid, "qbad", {"id": "qbad", "question": 42})
    mgr.close(wid)
    with caplog.at_level("WARNING", logger="adsci.app.sessions"):
        s = mgr.get(wid)
    assert s.questions == [] and any("qbad" in r.getMessage() for r in caplog.records)
    mgr.persist(s)
    assert [q["id"] for q in store.questions(wid)] == ["qbad"]

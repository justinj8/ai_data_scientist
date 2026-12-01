import io
import json
import time

import pytest

from adsci.llm.base import AuthError
from adsci.llm.types import ModelInfo

# Region shifts amount without defining it (a region that explains most of the variance is dropped as
# near-definitional), so the table yields a group-difference finding.
SMALL_CSV = "region,amount\n" + "".join(
    f"{r},{a}\n" for r, a in [("North", 10), ("South", 12), ("North", 13), ("South", 15), ("North", 11),
                              ("South", 11), ("North", 14), ("South", 16)] * 10)


def poll(fetch, until, timeout=30.0, interval=0.2):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = fetch()
        if until(last):
            return last
        time.sleep(interval)
    raise AssertionError(f"timed out waiting; last value: {last}")


def _wid(client) -> str:
    return client.get("/api/workspaces").json()["workspaces"][0]["id"]


def _briefing(client, wid):
    return lambda: client.get(f"/api/workspaces/{wid}/briefing").json()


def _done(s):
    return s["state"] in ("ready", "error")


def _upload_small(client, wid, name="small.csv"):
    r = client.post(f"/api/workspaces/{wid}/files", files={"file": (name, io.BytesIO(SMALL_CSV.encode()), "text/csv")})
    assert r.status_code == 200, r.text


def test_briefing_lifecycle(client):
    wid = _wid(client)
    assert client.get(f"/api/workspaces/{wid}/briefing").json() == {"state": "empty", "briefing": None, "error": None}
    client.post(f"/api/workspaces/{wid}/samples/retail")
    st = poll(_briefing(client, wid), until=lambda s: s["state"] == "ready", timeout=90)
    kinds = {f["kind"] for f in st["briefing"]["findings"]}
    assert {"trend", "seasonality", "ab_test", "drivers"} <= kinds and st["briefing"]["worded_by"] == "template"
    assert st["briefing"]["model_id"] is None and st["briefing"]["headline"] == st["briefing"]["findings"][0]["title"]
    fp = st["briefing"]["fingerprint"]
    assert client.post(f"/api/workspaces/{wid}/briefing/regenerate").status_code == 202
    assert client.get(f"/api/workspaces/{wid}/briefing").json()["state"] == "running"
    assert poll(_briefing(client, wid), until=lambda s: s["state"] == "ready", timeout=90)["briefing"]["fingerprint"] == fp


def test_briefing_is_stored_and_not_rebuilt_when_data_is_unchanged(client):
    wid = _wid(client)
    _upload_small(client, wid)
    st = poll(_briefing(client, wid), until=_done)
    assert st["state"] == "ready"
    created = st["briefing"]["created_at"]
    again = client.get(f"/api/workspaces/{wid}/briefing").json()
    assert again["state"] == "ready" and again["briefing"]["created_at"] == created
    stored = client.app.state.store.briefing(wid)
    assert stored and stored[0] == st["briefing"]["fingerprint"]


def test_new_data_changes_the_fingerprint_and_removal_empties(client):
    wid = _wid(client)
    _upload_small(client, wid)
    fp = poll(_briefing(client, wid), until=_done)["briefing"]["fingerprint"]
    _upload_small(client, wid, "other.csv")
    st = poll(_briefing(client, wid), until=lambda s: _done(s) and s["briefing"]["fingerprint"] != fp)
    assert st["state"] == "ready"
    assert client.delete(f"/api/workspaces/{wid}/sources/files").status_code == 204
    assert client.get(f"/api/workspaces/{wid}/briefing").json()["state"] == "empty"


def test_model_wording_when_the_pref_is_on(client):
    wid = _wid(client)
    calls = []

    class Adapter:
        async def complete_json(self, *, model, system, prompt, schema):
            calls.append(model)
            facts = json.loads(prompt[prompt.index("{"):])
            return {"headline": facts["findings"][0]["title"],
                    "findings": {facts["findings"][0]["id"]: {"title": "Plainly put.", "text": "No numbers here."}}}

    async def resolve(key):
        return Adapter(), ModelInfo(id="fake-model", provider="fake", family="other", display_name="Fake")

    client.app.state.models.resolve = resolve
    _upload_small(client, wid)
    st = poll(_briefing(client, wid), until=_done)
    assert st["briefing"]["worded_by"] == "model" and st["briefing"]["model_id"] == "fake-model"
    assert st["briefing"]["findings"][0]["title"] == "Plainly put." and calls == ["fake-model"]


def test_templates_when_the_pref_is_off_or_no_model(client):
    wid = _wid(client)
    called = []

    async def resolve(key):
        called.append(key)
        raise AuthError("no key", "anthropic")

    client.app.state.models.resolve = resolve
    _upload_small(client, wid)
    st = poll(_briefing(client, wid), until=_done)
    assert st["state"] == "ready" and st["briefing"]["worded_by"] == "template" and called
    client.patch("/api/preferences", json={"ai_briefing": False})
    called.clear()
    client.post(f"/api/workspaces/{wid}/briefing/regenerate")
    st = poll(_briefing(client, wid), until=_done)
    assert st["briefing"]["worded_by"] == "template" and called == []


def test_a_failing_run_reports_error_not_running(client, monkeypatch):
    import adsci.briefing.runner as runner_mod

    def boom(tables):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(runner_mod, "plan_findings", boom)
    wid = _wid(client)
    _upload_small(client, wid)
    st = poll(_briefing(client, wid), until=_done)
    assert st["state"] == "error" and "disk on fire" in st["error"] and st["briefing"] is None
    # A regenerate after the cause is fixed recovers.
    monkeypatch.undo()
    assert client.post(f"/api/workspaces/{wid}/briefing/regenerate").status_code == 202
    assert poll(_briefing(client, wid), until=_done)["state"] == "ready"


def test_deleting_a_workspace_cancels_its_run(client, monkeypatch):
    import adsci.briefing.runner as runner_mod

    real = runner_mod.plan_findings

    def slow(tables):
        time.sleep(1.5)
        return real(tables)

    monkeypatch.setattr(runner_mod, "plan_findings", slow)
    wid = client.post("/api/workspaces", json={"name": "Doomed"}).json()["id"]
    _upload_small(client, wid)
    assert client.get(f"/api/workspaces/{wid}/briefing").json()["state"] == "running"
    assert client.delete(f"/api/workspaces/{wid}").status_code == 204
    assert wid not in client.app.state.briefings._tasks
    time.sleep(2)
    assert client.app.state.store.briefing(wid) is None


def test_unknown_workspace_is_404(client):
    assert client.get("/api/workspaces/nope/briefing").status_code == 404
    assert client.post("/api/workspaces/nope/briefing/regenerate").status_code == 404


def test_preferences(client):
    assert client.get("/api/preferences").json() == {"ai_briefing": True}
    assert client.patch("/api/preferences", json={"ai_briefing": False}).json() == {"ai_briefing": False}
    assert client.get("/api/preferences").json() == {"ai_briefing": False}
    assert client.patch("/api/preferences", json={}).json() == {"ai_briefing": False}


@pytest.mark.parametrize("body", [{"ai_briefing": "yes please"}, {"ai_briefing": None}])
def test_preferences_rejects_bad_values(client, body):
    assert client.patch("/api/preferences", json=body).status_code == 422


def test_data_changed_during_a_build_is_rebuilt_without_polling(client, monkeypatch):
    import adsci.briefing.runner as runner_mod

    real = runner_mod.plan_findings

    def slow(tables):
        time.sleep(1)
        return real(tables)

    monkeypatch.setattr(runner_mod, "plan_findings", slow)
    wid = _wid(client)
    _upload_small(client, wid)
    poll(lambda: client.app.state.briefings.running(wid), until=bool)
    _upload_small(client, wid, "other.csv")  # arrives while the first build runs
    s = client.app.state.sessions.get(wid)
    want = runner_mod.fingerprint(s)
    stored = poll(lambda: client.app.state.store.briefing(wid), until=lambda b: b is not None and b[0] == want)
    assert {f["table"] for f in stored[1]["findings"]} == {"small", "other"}


def test_a_hung_model_falls_back_to_templates(client, monkeypatch):
    import asyncio

    import adsci.briefing.runner as runner_mod

    monkeypatch.setattr(runner_mod, "REWORD_TIMEOUT_S", 0.3)

    class Hung:
        async def complete_json(self, **kw):
            await asyncio.sleep(3600)

    async def resolve(key):
        return Hung(), ModelInfo(id="fake-model", provider="fake", family="other", display_name="Fake")

    client.app.state.models.resolve = resolve
    wid = _wid(client)
    _upload_small(client, wid)
    st = poll(_briefing(client, wid), until=_done, timeout=15)
    assert st["state"] == "ready" and st["briefing"]["worded_by"] == "template" and st["briefing"]["model_id"] is None


def test_an_unreadable_stored_briefing_is_rebuilt(client):
    wid = _wid(client)
    _upload_small(client, wid)
    st = poll(_briefing(client, wid), until=_done)
    fp = st["briefing"]["fingerprint"]
    client.app.state.store.put_briefing(wid, fp, {"written_by": "another version"})
    st = poll(_briefing(client, wid), until=lambda s: s["state"] == "ready", timeout=15)
    assert st["briefing"]["fingerprint"] == fp

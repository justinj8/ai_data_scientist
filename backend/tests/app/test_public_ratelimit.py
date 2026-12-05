import pytest
from fastapi import Request

from adsci.app.public import ratelimit
from adsci.app.public.ratelimit import SlidingWindow
from adsci.kernel.pool import KernelUserPool, PoolExhausted
from adsci.llm.fake import FakeAdapter
from adsci.llm.registry import AdapterFactory
from adsci.llm.types import ModelInfo, TextDelta, ToolCallEvent, ToolCallPart, TurnEnd, Usage
from tests.app.test_chat_route import parse_sse

U = Usage(input_tokens=1, output_tokens=1)
KEY = {"X-Model-Provider": "anthropic", "X-Model-Key": "sk-test-123"}
LIMIT_TEXT = "You've hit the demo's limit for now. Try again later."


def fast_adapter():
    return FakeAdapter(lambda messages: [TextDelta(text="ok"), TurnEnd(stop_reason="end_turn", usage=U)],
                       json_responses=[{"issues": []}])


@pytest.fixture
def fake_models(monkeypatch):
    monkeypatch.setattr(AdapterFactory, "for_api_key", lambda self, provider, key: fast_adapter())


def wid_of(client, **headers):
    return client.get("/api/workspaces", headers=headers).json()["workspaces"][0]["id"]


def ask(client, wid, **headers):
    return client.post(f"/api/workspaces/{wid}/ask", json={"question": "Hi?"}, headers={**KEY, **headers})


def test_sliding_window_allows_then_blocks_then_recovers(monkeypatch):
    now = [0.0]
    w = SlidingWindow(2, 10, clock=lambda: now[0])
    assert w.hit("k") and w.hit("k")
    assert not w.hit("k")
    assert w.hit("other")
    now[0] = 10.0
    assert w.hit("k")
    now[0] = 30.0
    monkeypatch.setattr(ratelimit, "_PRUNE_ABOVE", 0)
    assert w.hit("k")
    assert w._hits.keys() == {"k"}  # the idle key was dropped


def test_ask_31st_in_hour_is_429(public_client, fake_models, monkeypatch):
    a, _ = public_client
    monkeypatch.setattr(ratelimit.ask_limit, "per_visitor", 2)
    wid = wid_of(a)
    assert ask(a, wid).status_code == 200
    assert ask(a, wid).status_code == 200
    r = ask(a, wid)
    assert r.status_code == 429 and r.json()["detail"] == LIMIT_TEXT


def test_ask_limit_is_per_visitor(public_client, fake_models, monkeypatch):
    a, b = public_client
    monkeypatch.setattr(ratelimit.ask_limit, "per_visitor", 1)
    assert ask(a, wid_of(a)).status_code == 200
    assert ask(a, wid_of(a)).status_code == 429
    assert ask(b, wid_of(b)).status_code == 200


def test_ip_limit_applies_across_cookies(public_client, fake_models, monkeypatch):
    a, b = public_client
    monkeypatch.setattr(ratelimit.ask_limit, "per_ip", 2)
    ip = {"Fly-Client-IP": "203.0.113.7"}
    wa, wb = wid_of(a), wid_of(b)
    assert ask(a, wa, **ip).status_code == 200
    assert ask(b, wb, **ip).status_code == 200
    assert ask(a, wa, **ip).status_code == 429
    assert ask(b, wb, **{"Fly-Client-IP": "203.0.113.8"}).status_code == 200


def test_spoofed_forwarded_for_ignored(public_client, fake_models, monkeypatch):
    a, b = public_client
    monkeypatch.setattr(ratelimit.ask_limit, "per_ip", 1)
    ip = {"Fly-Client-IP": "203.0.113.7"}
    assert ask(a, wid_of(a), **ip, **{"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    # a different X-Forwarded-For does not buy a new allowance
    assert ask(b, wid_of(b), **ip, **{"X-Forwarded-For": "2.2.2.2"}).status_code == 429
    # without Fly-Client-IP there is no IP limit, whatever X-Forwarded-For says
    assert ask(b, wid_of(b), **{"X-Forwarded-For": "1.1.1.1"}).status_code == 200


def test_check_key_shares_the_ask_limit(public_client, monkeypatch):
    a, _ = public_client
    monkeypatch.setattr(ratelimit.ask_limit, "per_visitor", 2)
    # no key: still counted, answers 400 until the limit is reached
    assert a.post("/api/public/check-key").status_code == 400
    assert a.post("/api/public/check-key").status_code == 400
    assert a.post("/api/public/check-key").status_code == 429


def test_ask_without_key_counts(public_client, monkeypatch):
    a, _ = public_client
    monkeypatch.setattr(ratelimit.ask_limit, "per_visitor", 1)
    wid = wid_of(a)
    a.post(f"/api/workspaces/{wid}/ask", json={"question": "Hi?"})
    assert a.post(f"/api/workspaces/{wid}/ask", json={"question": "Hi?"}).status_code == 429


def test_upload_limit(public_client, monkeypatch):
    a, _ = public_client
    monkeypatch.setattr(ratelimit.upload_limit, "per_visitor", 1)
    wid = wid_of(a)

    def up():
        return a.post(f"/api/workspaces/{wid}/files", files={"file": ("a.csv", b"x\n1\n", "text/csv")})

    assert up().status_code == 200
    r = up()
    assert r.status_code == 429 and r.json()["detail"] == LIMIT_TEXT


def test_create_limit_covers_create_and_duplicate(public_client, monkeypatch):
    a, _ = public_client
    monkeypatch.setattr(ratelimit.create_limit, "per_visitor", 2)
    wid = wid_of(a)  # the default workspace does not count against the visitor
    assert a.post("/api/workspaces").status_code == 200
    assert a.post(f"/api/workspaces/{wid}/duplicate").status_code == 200
    r = a.post("/api/workspaces")
    assert r.status_code == 429 and r.json()["detail"] == LIMIT_TEXT


def test_cookieless_default_workspaces_count_against_the_ip(public_client, monkeypatch):
    a, _ = public_client
    monkeypatch.setattr(ratelimit.create_limit, "per_ip", 2)
    ip = {"Fly-Client-IP": "203.0.113.9"}
    store = a.app.state.store
    codes = []
    for _ in range(3):
        a.cookies.clear()  # a fresh visitor each time
        codes.append(a.get("/api/workspaces", headers=ip).status_code)
    assert codes == [200, 200, 429]
    assert len(store.list(None)) == 2
    # a visitor who already has a workspace is not counted again
    a.cookies.clear()
    ip2 = {"Fly-Client-IP": "203.0.113.10"}
    for _ in range(4):
        assert a.get("/api/workspaces", headers=ip2).status_code == 200


def test_limits_off_in_local_mode(client, monkeypatch):
    monkeypatch.setattr(ratelimit.create_limit, "per_visitor", 1)
    monkeypatch.setattr(ratelimit.create_limit, "per_ip", 1)
    for _ in range(3):
        assert client.post("/api/workspaces", headers={"Fly-Client-IP": "203.0.113.7"}).status_code == 200


def test_pool_exhausted_is_503(public_client, monkeypatch):
    a, _ = public_client

    async def boom(request: Request):
        raise PoolExhausted("all taken")

    a.app.add_api_route("/api/_busy", boom)
    r = a.get("/api/_busy")
    assert r.status_code == 503 and r.json()["detail"] == "Busy, try again in a minute."


def test_pool_exhausted_inside_ask_stream_is_a_retry_error(public_client, monkeypatch):
    a, _ = public_client

    def acquire(self):
        raise PoolExhausted("all taken")

    monkeypatch.setattr(KernelUserPool, "acquire", acquire)
    a.app.state.sessions.kernel_pool = KernelUserPool(["u1"])
    adapter = FakeAdapter([
        [ToolCallEvent(call=ToolCallPart(id="c", name="run_python", arguments={"code": "1+1", "purpose": "p"})),
         TurnEnd(stop_reason="tool_use", usage=U)],
    ])
    monkeypatch.setattr(AdapterFactory, "for_api_key", lambda self, provider, key: adapter)
    wid = wid_of(a)
    events = parse_sse(ask(a, wid).text)
    err = events[-1]
    assert err["type"] == "error" and err["message"] == "Busy, try again in a minute." and err["user_action"] == "retry"


def test_pool_exhausted_stays_a_tool_result_in_local_mode(client, monkeypatch):
    def acquire(self):
        raise PoolExhausted("all taken")

    monkeypatch.setattr(KernelUserPool, "acquire", acquire)
    client.app.state.sessions.kernel_pool = KernelUserPool(["u1"])
    adapter = FakeAdapter([
        [ToolCallEvent(call=ToolCallPart(id="c", name="run_python", arguments={"code": "1+1", "purpose": "p"})),
         TurnEnd(stop_reason="tool_use", usage=U)],
        [TextDelta(text="Could not run it."), TurnEnd(stop_reason="end_turn", usage=U)],
    ], json_responses=[{"issues": []}])

    async def resolve(key):
        return adapter, ModelInfo(id="fake-model", provider="fake", family="other", display_name="Fake")

    client.app.state.models.resolve = resolve
    wid = client.post("/api/workspaces").json()["id"]
    events = parse_sse(client.post(f"/api/workspaces/{wid}/ask", json={"question": "q"}).text)
    assert events[-1]["type"] == "done"
    out = next(e for e in events if e["type"] == "step_output")
    assert "PoolExhausted" in out["blocks"][0]["message"]

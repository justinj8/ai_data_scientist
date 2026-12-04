import logging

import pytest

from adsci.app.public.keys import KeyRedactingFilter, scrub
from adsci.llm.base import ProviderError
from adsci.llm.fake import FakeAdapter
from adsci.llm.registry import AdapterFactory
from adsci.llm.types import ModelInfo, TextDelta, TurnEnd, Usage
from tests.app.test_chat_route import parse_sse

SECRET = "sk-test-SECRET987"
HEADERS = {"X-Model-Provider": "anthropic", "X-Model-Key": "sk-test-123"}
U = Usage(input_tokens=1, output_tokens=1)


def ok_adapter():
    return FakeAdapter(lambda messages: [TextDelta(text="ok"), TurnEnd(stop_reason="end_turn", usage=U)],
                       json_responses=[{"issues": []}])


def patch_factory(monkeypatch, adapter, calls=None):
    def for_api_key(self, provider, key):
        if calls is not None:
            calls.append((provider, key))
        return adapter

    monkeypatch.setattr(AdapterFactory, "for_api_key", for_api_key)


def ask(client, headers=None, **body):
    wid = client.get("/api/workspaces").json()["workspaces"][0]["id"]
    r = client.post(f"/api/workspaces/{wid}/ask", json={"question": "Hi?", **body}, headers=headers or {})
    return parse_sse(r.text)


def test_ask_uses_header_key(public_client, monkeypatch):
    a, _ = public_client
    calls = []
    patch_factory(monkeypatch, ok_adapter(), calls)
    events = ask(a, HEADERS)
    assert events[-1]["type"] == "done", events
    assert calls == [("anthropic", "sk-test-123")]


def test_header_names_are_case_insensitive(public_client, monkeypatch):
    a, _ = public_client
    calls = []
    patch_factory(monkeypatch, ok_adapter(), calls)
    events = ask(a, {"x-model-provider": "anthropic", "x-model-key": "sk-test-123"})
    assert events[-1]["type"] == "done" and calls == [("anthropic", "sk-test-123")]


def test_ask_without_key_explains(public_client):
    a, _ = public_client
    events = ask(a)
    assert events[-1]["type"] == "error"
    assert events[-1]["message"].startswith("Add your own API key")
    assert events[-1]["user_action"] == "update_credentials"


def test_ask_with_unknown_provider_explains(public_client):
    a, _ = public_client
    events = ask(a, {"X-Model-Provider": "nope", "X-Model-Key": "sk-test-123"})
    assert events[-1]["user_action"] == "update_credentials"


def test_ask_model_from_another_provider(public_client, monkeypatch):
    a, _ = public_client
    patch_factory(monkeypatch, ok_adapter())
    events = ask(a, HEADERS, model="gpt-6.2-astra")
    assert events[-1]["type"] == "error" and events[-1]["user_action"] == "switch_model"
    assert ask(a, HEADERS, model="grok")[-1]["user_action"] == "switch_model"


def test_key_never_persisted(public_client, monkeypatch, caplog):
    a, _ = public_client
    patch_factory(monkeypatch, ok_adapter())
    with caplog.at_level(logging.DEBUG):
        events = ask(a, {"X-Model-Provider": "anthropic", "X-Model-Key": SECRET})
    assert events[-1]["type"] == "done"
    data_dir = a.app.state.settings.data_dir
    files = [p for p in data_dir.rglob("*") if p.is_file()]
    assert files
    assert not [p for p in files if SECRET.encode() in p.read_bytes()]
    assert SECRET not in caplog.text


def test_provider_error_echoing_key_is_scrubbed(public_client, monkeypatch):
    a, _ = public_client
    bad = FakeAdapter([ProviderError(f"bad key {SECRET}", "anthropic")] * 3)
    patch_factory(monkeypatch, bad)
    events = ask(a, {"X-Model-Provider": "anthropic", "X-Model-Key": SECRET})
    err = events[-1]
    assert err["type"] == "error" and "[key]" in err["message"] and SECRET not in err["message"]


def test_check_key_returns_models(public_client, monkeypatch):
    a, _ = public_client
    calls = []
    patch_factory(monkeypatch, ok_adapter(), calls)
    r = a.post("/api/public/check-key", headers=HEADERS)
    assert r.status_code == 200
    models = r.json()["models"]
    assert [m["key"] for m in models] == ["opus", "sonnet"]
    assert all(m["available"] and m["billed_to"] == "api_key" for m in models)
    assert calls == [("anthropic", "sk-test-123")]


def test_check_key_rejects_bad_provider(public_client):
    a, _ = public_client
    r = a.post("/api/public/check-key", headers={"X-Model-Provider": "nope", "X-Model-Key": "sk-test-123"})
    assert r.status_code == 400


def test_check_key_bad_key_is_scrubbed(public_client, monkeypatch):
    a, _ = public_client

    class Bad(FakeAdapter):
        async def list_models(self) -> list[ModelInfo]:
            raise ProviderError(f"rejected {SECRET}", "anthropic")

    patch_factory(monkeypatch, Bad([]))
    r = a.post("/api/public/check-key", headers={"X-Model-Provider": "anthropic", "X-Model-Key": SECRET})
    assert r.status_code == 400 and SECRET not in r.text and "[key]" in r.text


def test_check_key_local_mode_404(client):
    assert client.post("/api/public/check-key", headers=HEADERS).status_code == 404


@pytest.mark.parametrize("text,out", [
    ("bad key sk-test-SECRET987 here", "bad key [key] here"),
    ("prefix sk-test-SECR only", "prefix [key] only"),
    ("short sk-test", "short sk-test"),
])
def test_scrub(text, out):
    assert scrub(text, SECRET) == out


def test_log_filter_scrubs_key_shapes():
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "headers %s and xai-abcDEF123 and X-Model-Key: hunter2", ("sk-ant-api03-zzz",), None)
    assert KeyRedactingFilter().filter(rec)
    assert rec.getMessage() == "headers [key] and [key] and X-Model-Key: [key]"


def test_redaction_keeps_uvicorn_access_records_formattable():
    from uvicorn.logging import AccessFormatter

    from adsci.app.public.keys import install_log_redaction

    install_log_redaction()
    rec = logging.getLogger("uvicorn.access").makeRecord(
        "uvicorn.access", logging.INFO, "f", 1, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1", "POST", "/api/x?k=sk-test-SECRET987", "1.1", 200), None)
    line = AccessFormatter("%(message)s", use_colors=False).format(rec)
    assert "POST" in line and "200" in line and SECRET not in line and "[key]" in line


def test_log_filter_scrubs_objects_that_carry_a_key():
    err = RuntimeError("provider said: bad key sk-ant-api03-zzz")
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "failed: %s after %d tries (%r)", (err, 3, [1]), None)
    assert KeyRedactingFilter().filter(rec)
    assert rec.getMessage() == "failed: provider said: bad key [key] after 3 tries ([1])"
    assert rec.args[1] == 3  # numbers stay numbers, so %d still formats


def test_log_filter_keeps_objects_without_a_key():
    err = RuntimeError("nothing secret")
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "failed: %r", (err,), None)
    KeyRedactingFilter().filter(rec)
    assert rec.args[0] is err and rec.getMessage() == "failed: RuntimeError('nothing secret')"

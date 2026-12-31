import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from adsci.app.main import create_app
from adsci.config import Settings


@pytest.fixture(autouse=True)
def _no_ambient_provider_keys(monkeypatch):
    monkeypatch.setenv("ADSCI_ALLOWED_HOSTS", '["127.0.0.1", "localhost", "testserver"]')
    # The startup warm-up imports plotly, sklearn and the SDKs in a thread; tests that want it turn it back on.
    monkeypatch.setenv("ADSCI_WARM_IMPORTS", "false")
    monkeypatch.setenv("ADSCI_PRESTART_KERNEL", "false")  # questions in tests start no kernels they don't use
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "data", secret_key_file=tmp_path / "secret.key")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live_app(tmp_path):
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    app = create_app(Settings(data_dir=tmp_path / "data", internal_base_url=base, secret_key_file=tmp_path / "secret.key"))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield app, base
    server.should_exit = True
    t.join(timeout=10)

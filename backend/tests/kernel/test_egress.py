"""Public mode: a sandboxed kernel reaches nothing on the network except the app's data bridge.

The firewall is installed by the Docker image's entrypoint, so these run only inside the container:
    docker run --rm --cap-add NET_ADMIN -e ADSCI_PUBLIC=true -e ADSCI_EGRESS_TEST=1 <image> \
        sh -c "cd /app/backend && .venv/bin/pytest -m egress -q"
"""

import os
import socket
import threading
import time

import pytest
import uvicorn

from adsci.app.main import create_app
from adsci.config import Settings
from adsci.tools.base import ToolContext

pytestmark = [
    pytest.mark.egress,
    pytest.mark.skipif(os.environ.get("ADSCI_EGRESS_TEST") != "1", reason="runs inside the Docker image only"),
]

PUBLIC_IP = ("1.1.1.1", 443)


def _own_address() -> str:
    """The container's non-loopback address (a UDP connect sends nothing)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(PUBLIC_IP)
        return s.getsockname()[0]


@pytest.fixture
async def kernel(tmp_path):
    """A kernel started the way the app starts one: as a pool user, with the bridge on the app's real port."""
    port = Settings().port  # the only port the firewall lets kernels reach
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key_file=tmp_path / "secret.key",
        internal_base_url=f"http://127.0.0.1:{port}",
        allowed_hosts=["adsci-demo.fly.dev"],  # as on Fly: only the public host
    )
    assert settings.kernel_users, "needs the image's sandbox users"
    app = create_app(settings)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, f"could not serve the bridge on 127.0.0.1:{port}"
    session = app.state.sessions.create()
    assert session.files is not None  # opens the file source, which sql() queries by default
    k = await ToolContext(session, settings).kernel()
    yield k
    await k.shutdown()
    session.kernel = None
    session.kernel_pool.release(session.kernel_user)
    server.should_exit = True
    t.join(timeout=10)


async def test_kernel_cannot_reach_internet(kernel):
    socket.create_connection(PUBLIC_IP, timeout=5).close()  # the app itself keeps its network access
    r = await kernel.execute("import urllib.request\nurllib.request.urlopen('https://example.com', timeout=5)", 30)
    assert r.error is not None, "kernel fetched https://example.com"
    r = await kernel.execute(f"import socket\nsocket.create_connection({PUBLIC_IP!r}, timeout=5)", 30)
    assert r.error is not None and r.error.ename == "ConnectionRefusedError", r.error or "kernel connected out"


async def test_kernel_cannot_resolve_dns(kernel):
    socket.gethostbyname("example.com")  # the app itself can resolve
    r = await kernel.execute("import socket\nsocket.gethostbyname('example.com')", 30)
    assert r.error is not None and r.error.ename == "gaierror", r.error or "kernel resolved example.com"


async def test_kernel_cannot_serve_off_loopback(kernel):
    r = await kernel.execute("import socket\nsrv = socket.create_server(('0.0.0.0', 0))\nprint(srv.getsockname()[1])", 30)
    assert r.error is None, r.error
    port = int(r.stdout)
    socket.create_connection(("127.0.0.1", port), timeout=5).close()  # the app's way in still works
    own = _own_address()  # outside the raises block: a missing route must fail the test, not pass it
    with pytest.raises(OSError):  # no reply leaves for anyone else
        socket.create_connection((own, port), timeout=3).close()


async def test_kernel_bridge_still_works(kernel):
    r = await kernel.execute("print(int(sql('select 1 as n').n[0]))", 30)
    assert r.error is None, r.error
    assert r.stdout.strip() == "1"

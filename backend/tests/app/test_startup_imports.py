"""Startup stays light: the slow libraries load after the port opens (warm-up) or on first use, never in create_app."""

import json
import subprocess
import sys
import textwrap
import time

from fastapi.testclient import TestClient

from adsci.agent.orchestrator import Orchestrator
from adsci.agent.verifier import Verifier
from adsci.app import main
from adsci.app.main import create_app
from adsci.config import Settings
from adsci.tools.base import ToolRegistry, default_registry

# Each of these costs from a quarter of a second to over a second to import on a shared CPU.
HEAVY = ["sklearn", "statsmodels", "scipy", "anthropic", "openai", "plotly", "jupyter_client", "nbformat"]


def test_create_app_does_not_import_heavy_libraries(tmp_path):
    # A fresh interpreter: this test process has imported everything already.
    script = textwrap.dedent(
        f"""
        import json, sys
        from adsci.app.main import create_app
        from adsci.config import Settings

        create_app(Settings(data_dir={str(tmp_path / "data")!r}, secret_key="testkeytestkeytestkeytestkey12345"))
        print(json.dumps([m for m in {HEAVY!r} if m in sys.modules]))
        """
    )
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120, check=True)
    assert json.loads(out.stdout.strip().splitlines()[-1]) == []


def test_analytics_package_is_lazy():
    script = textwrap.dedent(
        """
        import json, sys
        from adsci.analytics.profile import semantic_type
        import adsci.analytics as analytics

        before = [m for m in ("sklearn", "statsmodels", "scipy") if m in sys.modules]
        ns = {}
        exec("from adsci.analytics import *", ns)
        print(json.dumps({"before": before, "star": sorted(k for k in ns if not k.startswith("__")),
                          "all": sorted(analytics.__all__)}))
        """
    )
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120, check=True)
    res = json.loads(out.stdout.strip().splitlines()[-1])
    assert res["before"] == []
    assert res["star"] == res["all"] and "train_and_evaluate" in res["star"]


def test_orchestrator_builds_its_registry_on_first_use(settings):
    calls = []

    def factory() -> ToolRegistry:
        calls.append(1)
        return default_registry()

    orch = Orchestrator(factory, Verifier(settings), settings)
    assert calls == []
    assert "run_sql" in orch.registry.names()
    orch.registry.specs()
    assert calls == [1]
    # A ready registry is used as is.
    reg = default_registry()
    assert Orchestrator(reg, Verifier(settings), settings).registry is reg


def test_warm_imports_logs_failures_and_still_builds_the_registry(settings, monkeypatch, caplog):
    monkeypatch.setattr(main, "WARM_MODULES", ("adsci_no_such_module", "json"))
    built = []
    orch = Orchestrator(lambda: built.append(1) or default_registry(), Verifier(settings), settings)
    main.warm_imports(orch)
    assert built == [1]
    assert any("adsci_no_such_module" in r.getMessage() for r in caplog.records)


def test_lifespan_warms_up_in_the_background(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "WARM_DELAY_S", 0)
    app = create_app(Settings(data_dir=tmp_path / "data", secret_key="testkeytestkeytestkeytestkey12345",
                              warm_imports=True))
    assert app.state.orchestrator._registry is None
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 200
        deadline = time.monotonic() + 60
        while app.state.orchestrator._registry is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert app.state.orchestrator._registry is not None

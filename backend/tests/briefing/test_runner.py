import hashlib
import json
from types import SimpleNamespace

import pandas as pd
import pytest

import adsci.briefing.runner as runner_mod
from adsci.briefing.runner import BriefingRunner


class FakeSource:
    kind = "database"
    dialect = "mysql"

    def __init__(self, df):
        self.df = df
        self.sql = []

    def query(self, sql, limit=None):
        self.sql.append(sql)
        return self.df.head(limit)


@pytest.fixture
def load(sample, monkeypatch):
    monkeypatch.setattr(runner_mod, "LOAD_ROWS", 30_000)
    orders = pd.read_csv(sample.dir / "orders.csv")

    def run(row_count):
        src = FakeSource(orders)
        session = SimpleNamespace(sources={"db": src})
        [frame] = BriefingRunner(None, None, None)._load(session, [("db", "orders", row_count)])
        return frame, src

    return run


@pytest.mark.parametrize("row_count", [None, 1_000, 30_000])
def test_a_cut_table_with_an_unknown_or_low_count_is_marked_truncated(load, row_count):
    frame, src = load(row_count)
    assert len(frame.df) == 30_000 and frame.truncated and frame.total_rows == 0
    assert src.sql == ["SELECT * FROM orders LIMIT 30000"]


def test_a_known_larger_count_is_kept(load):
    frame, _ = load(71_630)
    assert frame.total_rows == 71_630 and not frame.truncated


def test_a_table_smaller_than_the_limit_is_complete(load, sample, monkeypatch):
    monkeypatch.setattr(runner_mod, "LOAD_ROWS", 200_000)
    frame, _ = load(None)
    assert len(frame.df) == 71_630 and not frame.truncated and frame.total_rows == 0


# --- combined datasets ----------------------------------------------------------------------------------------


def test_pick_tables_puts_combined_first_and_skips_their_inputs(monkeypatch):
    from adsci.briefing.runner import MAX_TABLES, pick_tables

    tables = [("db", "orders", 71_630), ("files", "targets", 48), ("files", "customers", 5_000),
              ("files", "experiment", 20_000), ("files", "big", 90_000), ("files", "other", 10),
              ("combined", "orders_targets", 48), ("combined", "summary", 4)]
    inputs = {("combined", "orders_targets"): [("db", "orders"), ("files", "targets")],
              ("combined", "summary"): [("combined", "orders_targets")]}
    picked = [k[:2] for k in pick_tables(tables, inputs)]
    # the dataset no other dataset reads comes first; orders_targets is its input, so it's skipped, and the
    # database orders stays in because orders_targets (which holds it) wasn't picked
    assert picked == [("combined", "summary"), ("files", "big"), ("db", "orders"), ("files", "experiment")]
    assert len(picked) == MAX_TABLES

    picked = [k[:2] for k in pick_tables(tables, {("combined", "orders_targets"): [("db", "orders"), ("files", "targets")]})]
    assert picked == [("combined", "orders_targets"), ("combined", "summary"), ("files", "big"), ("files", "experiment")]
    assert [k[:2] for k in pick_tables(tables[:6])] == [("files", "big"), ("db", "orders"), ("files", "experiment"),
                                                        ("files", "customers")]  # unchanged without datasets


@pytest.fixture
def combined_ws(settings):
    from adsci.app.sessions import SessionManager
    from adsci.combine.recipe import Recipe
    from tests.combine.conftest import RECIPE_ORDERS_SUMMED_JOIN_TARGETS, sample_workspace

    mgr = SessionManager(settings)
    s = sample_workspace(mgr)
    d = s.combine.create(Recipe.model_validate(RECIPE_ORDERS_SUMMED_JOIN_TARGETS))
    yield s, d
    mgr.close_all()


def test_fingerprint_changes_on_refresh_and_edit(combined_ws):
    from adsci.combine.recipe import Recipe
    from tests.combine.conftest import RECIPE_ORDERS_SUMMED_JOIN_TARGETS

    s, d = combined_ws
    fp = runner_mod.fingerprint(s)
    assert runner_mod.fingerprint(s) == fp
    s.combine.refresh(d.id)  # same rows, a newer snapshot
    fp2 = runner_mod.fingerprint(s)
    assert fp2 != fp
    edited = {**RECIPE_ORDERS_SUMMED_JOIN_TARGETS, "keep": "matches"}  # same name, same rows: only the recipe
    s.combine.update(d.id, Recipe.model_validate(edited))
    assert runner_mod.fingerprint(s) != fp2


def test_fingerprint_without_datasets_is_unchanged(settings):
    from adsci.app.sessions import SessionManager
    from tests.combine.conftest import SAMPLE_OUT

    mgr = SessionManager(settings)
    s = mgr.create("Plain")
    s.files.add_file(SAMPLE_OUT / "customers.csv")
    s.files.execute("UPDATE _adsci_tables SET loaded_at = NULL")  # stored before uploads were stamped
    # a workspace without combined datasets or stamps keeps the fingerprint it had before, so its briefing isn't
    # rebuilt
    assert runner_mod.fingerprint(s) == hashlib.sha256(json.dumps(sorted(runner_mod.list_tables(s), key=str)).encode()).hexdigest()
    mgr.close_all()


def test_fingerprint_changes_on_a_same_row_count_reupload(settings, tmp_path):
    from adsci.app.sessions import SessionManager

    mgr = SessionManager(settings)
    s = mgr.create("Plain")
    (tmp_path / "t.csv").write_text("a\n1\n")
    s.files.add_file(tmp_path / "t.csv")
    fp = runner_mod.fingerprint(s)
    assert runner_mod.fingerprint(s) == fp
    (tmp_path / "t.csv").write_text("a\n2\n")
    s.files.add_file(tmp_path / "t.csv")
    assert runner_mod.list_tables(s) == [("files", "t", 1)] and runner_mod.fingerprint(s) != fp
    mgr.close_all()


def test_load_prioritizes_combined_and_skips_its_inputs(combined_ws):
    s, _ = combined_ws
    frames = BriefingRunner(None, None, None)._load(s, runner_mod.list_tables(s))
    names = [(f.source, f.table) for f in frames]
    assert names[0] == ("combined", "orders_targets")
    assert ("retail_sqlite", "orders") not in names and ("files", "retail_workbook__targets") not in names
    assert len(frames[0].df) == 48 and not frames[0].truncated


def test_a_partial_dataset_is_loaded_as_truncated(settings):
    from adsci.app.sessions import SessionManager
    from adsci.combine.recipe import Recipe
    from tests.combine.conftest import RECIPE_ORDERS_JOIN_CUSTOMERS, sample_workspace

    mgr = SessionManager(settings)
    s = sample_workspace(mgr)
    s.combine.cap = 1_000  # orders is cut at 1,000 rows: the dataset is partial
    d = s.combine.create(Recipe.model_validate(RECIPE_ORDERS_JOIN_CUSTOMERS))
    assert d.status == "partial"
    frames = BriefingRunner(None, None, None)._load(s, runner_mod.list_tables(s))
    [frame] = [f for f in frames if f.source == "combined"]
    assert frame.truncated and frame.total_rows == 0 and len(frame.df) == 1_000
    mgr.close_all()


def test_combined_frames_carry_the_dataset_name(combined_ws):
    s, _ = combined_ws
    frames = BriefingRunner(None, None, None)._load(s, runner_mod.list_tables(s))
    assert frames[0].label == "orders + targets" and frames[0].table == "orders_targets"
    assert all(f.label is None for f in frames[1:])


def test_planning_caps_native_threads_in_its_worker(monkeypatch):
    """The briefing's models run with one native thread in the planning worker (the OpenMP cap is per thread, so it
    has to be set inside the worker), and the cap is lifted afterwards."""
    import threading

    import sklearn.ensemble  # noqa: F401 - loads scikit-learn's OpenMP runtime
    from threadpoolctl import threadpool_info

    seen = {}
    monkeypatch.setattr(runner_mod, "plan_findings", lambda frames: seen.setdefault("pools", threadpool_info()))
    worker = threading.Thread(target=runner_mod._plan_in_background, args=([],))
    worker.start()
    worker.join()
    assert seen["pools"], "no native thread pool was found to cap"
    assert {p["num_threads"] for p in seen["pools"]} == {runner_mod.BACKGROUND_THREADS}


def test_planner_loads_on_first_briefing_not_at_import():
    import subprocess
    import sys

    code = ("import sys, adsci.briefing, adsci.briefing.runner; "
            "print('adsci.briefing.planner' in sys.modules, 'plotly' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()
    assert out == ["False", "False"]

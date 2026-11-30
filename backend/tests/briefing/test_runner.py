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

import hashlib

import pandas as pd

from adsci.samples import generate

# SHA-256 of the v1 generator output, recorded before experiment.csv was added.
ORDERS_SHA_V1 = "26fe029c87da79c085098adee66f47db749bd8e608956b4e7078fb79e3b9fda8"
CUSTOMERS_SHA_V1 = "4b2bc1854835580f2618b6399fb6161ae226470634d145e59bdd63ac783593f1"


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

SPIKES = {"2024-03-14", "2024-07-04", "2024-09-21", "2025-02-10", "2025-06-18"}


def test_planted_truths(tmp_path):
    gt = generate(tmp_path, seed=42)
    assert 0.06 <= gt["yoy_revenue_growth_2025"] <= 0.12
    assert 1.08 <= gt["west_aov_ratio"] <= 1.16
    assert gt["promo_aov_uplift"] > 0.05
    assert set(gt["anomaly_spike_dates"]) == SPIKES
    assert set(gt["outage_dates"]) == {"2024-11-05", "2025-08-12"}
    assert 0.15 <= gt["churn_rate"] <= 0.25
    assert gt["churn_top_drivers"][0] in {"last_login_days", "support_tickets"}
    assert gt["region_churn_p_value"] > 0.05
    assert gt["top_category_2025"] in {"Electronics", "Home", "Apparel", "Beauty", "Sports"}
    assert 0.25 < gt["q4_share_2024"] < 0.40


def test_outputs_exist_and_deterministic(tmp_path):
    a = generate(tmp_path / "a", seed=42)
    b = generate(tmp_path / "b", seed=42)
    assert a == b
    for name in ["orders.csv", "customers.csv", "retail_workbook.xlsx", "retail.db", "ground_truth.json"]:
        assert (tmp_path / "a" / name).exists()


def test_workbook_sheets(tmp_path):
    import openpyxl

    generate(tmp_path, seed=42)
    wb = openpyxl.load_workbook(tmp_path / "retail_workbook.xlsx", read_only=True)
    assert wb.sheetnames == ["Orders_2025", "Targets", "Notes", "Scratch"]


def test_experiment_planted(tmp_path):
    gt = generate(tmp_path)
    e = pd.read_csv(tmp_path / "experiment.csv")
    assert len(e) == 20000 and (e.variant.value_counts() == 10000).all()
    assert list(e.columns) == ["visitor_id", "assigned_at", "variant", "device", "converted"]
    assert e.visitor_id.min() == 1 and e.visitor_id.max() == 20000
    assert e.assigned_at.min() >= "2025-03-01" and e.assigned_at.max() <= "2025-04-30"
    assert abs((e.device == "desktop").mean() - 0.55) < 0.02
    assert abs(e[e.variant == "A"].converted.mean() - 0.100) < 0.008
    assert abs(e[e.variant == "B"].converted.mean() - 0.115) < 0.008
    assert gt["ab_true_rate_a"] == 0.100 and gt["ab_true_rate_b"] == 0.115
    assert gt["ab_true_lift_abs"] == 0.015 and gt["n_visitors"] == 20000
    assert gt["ab_observed_rate_a"] == e[e.variant == "A"].converted.mean()
    assert gt["ab_observed_rate_b"] == e[e.variant == "B"].converted.mean()


def test_experiment_in_sqlite(tmp_path):
    import sqlite3

    generate(tmp_path)
    with sqlite3.connect(tmp_path / "retail.db") as con:
        assert con.execute("select count(*) from experiment").fetchone()[0] == 20000


def test_existing_files_unchanged(tmp_path):
    generate(tmp_path)
    assert _sha(tmp_path / "orders.csv") == ORDERS_SHA_V1
    assert _sha(tmp_path / "customers.csv") == CUSTOMERS_SHA_V1


def test_ensure_samples_regenerates_a_v1_samples_dir_without_the_experiment(tmp_path, monkeypatch):
    import sqlite3
    from types import SimpleNamespace

    import adsci.samples as samples

    monkeypatch.setattr(samples, "__file__", str(tmp_path / "nowhere" / "a" / "b" / "samples.py"))
    out = tmp_path / "data" / "samples"
    generate(out)
    (out / "experiment.csv").unlink()  # what a v1 build left behind
    with sqlite3.connect(out / "retail.db") as con:
        con.execute("drop table experiment")
    settings = SimpleNamespace(sample_dir=None, data_dir=tmp_path / "data")
    assert samples.ensure_samples(settings) == out
    assert (out / "experiment.csv").exists()
    with sqlite3.connect(out / "retail.db") as con:
        assert con.execute("select count(*) from experiment").fetchone()[0] > 0


def test_ensure_samples_skips_a_configured_dir_missing_the_experiment(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import adsci.samples as samples

    monkeypatch.setattr(samples, "__file__", str(tmp_path / "nowhere" / "a" / "b" / "samples.py"))
    old = tmp_path / "old"
    generate(old)
    (old / "experiment.csv").unlink()
    settings = SimpleNamespace(sample_dir=old, data_dir=tmp_path / "data")
    got = samples.ensure_samples(settings)
    assert got != old and (got / "experiment.csv").exists()

import numpy as np
import pandas as pd
import pytest

from adsci.analytics.drivers import explain_change
from adsci.analytics.regression import regression_analysis


def _sales():
    # North doubles, South stays flat; channel shifts the same in every region.
    rows = []
    for period, north in (("before", 100), ("after", 200)):
        for region, units in (("North", north), ("South", 100)):
            for channel in ("web", "store"):
                rows += [{"period": period, "region": region, "channel": channel, "revenue": 10.0}] * (units // 2)
    return pd.DataFrame(rows)


def test_sum_contributions_add_up_and_find_the_segment():
    r = explain_change(_sales(), "revenue", "period", "before", "after", ["channel", "region"])
    assert r.change == pytest.approx(1000.0) and r.rel_change == pytest.approx(0.5)
    assert r.dimensions[0].dimension == "region"  # the uneven one ranks first
    top = r.dimensions[0].segments[0]
    assert top.segment == "North" and top.share_of_change == pytest.approx(1.0)
    for d in r.dimensions:
        assert sum(s.contribution for s in d.segments) == pytest.approx(r.change)
    assert r.volume_effect == pytest.approx(1000.0) and r.average_effect == pytest.approx(0.0)
    assert r.dimensions[1].unevenness < r.dimensions[0].unevenness


def test_mean_splits_mix_and_rate_exactly():
    # Rates stay the same within each segment; only the mix moves towards the high-converting segment.
    before = pd.DataFrame({"p": "b", "seg": ["hi"] * 200 + ["lo"] * 800, "y": [1] * 100 + [0] * 100 + [1] * 80 + [0] * 720})
    after = pd.DataFrame({"p": "a", "seg": ["hi"] * 600 + ["lo"] * 400, "y": [1] * 300 + [0] * 300 + [1] * 40 + [0] * 360})
    r = explain_change(pd.concat([before, after]), "y", "p", "b", "a", ["seg"], agg="mean")
    d = r.dimensions[0]
    assert r.change == pytest.approx(0.34 - 0.18)
    assert d.mix_effect + d.rate_effect == pytest.approx(r.change)
    assert d.rate_effect == pytest.approx(0.0) and d.mix_effect == pytest.approx(r.change)


def test_explain_change_errors_are_helpful():
    df = _sales()
    with pytest.raises(ValueError, match="No rows where period"):
        explain_change(df, "revenue", "period", "before", "later", ["region"])
    with pytest.raises(ValueError, match="at least one dimension"):
        explain_change(df, "revenue", "period", "before", "after", [])


def test_ols_recovers_coefficients_with_controls():
    rng = np.random.default_rng(14)
    n = 3000
    z = rng.normal(size=n)
    x = 0.7 * z + rng.normal(size=n)  # confounded with z
    g = rng.choice(["a", "b", "c"], n, p=[0.5, 0.3, 0.2])
    y = 1.5 * x + 2.0 * z + np.select([g == "b", g == "c"], [1.0, -1.0], 0.0) + rng.normal(0, 1, n)
    df = pd.DataFrame({"y": y, "x": x, "z": z, "g": g})
    r = regression_analysis(df, "y", ["x", "z", "g"])
    co = {c.term: c for c in r.coefficients}
    assert r.kind == "ols" and r.references == {"g": "a"}
    for term, true in (("x", 1.5), ("z", 2.0), ("g=b", 1.0), ("g=c", -1.0)):
        assert co[term].ci_low < true < co[term].ci_high
    assert co["x"].std_coef is not None and co["g=b"].std_coef is None
    assert "causal only if" in r.interpretation and "vs g=a" in r.interpretation


def test_logit_reports_odds_ratios_and_flags_collinearity():
    rng = np.random.default_rng(15)
    n = 4000
    x = rng.normal(size=n)
    dup = x + rng.normal(0, 0.01, n)
    y = (rng.random(n) < 1 / (1 + np.exp(-(0.8 * x - 0.5)))).astype(int)
    r = regression_analysis(pd.DataFrame({"y": y, "x": x, "dup": dup}), "y", ["x", "dup"])
    assert r.kind == "logit" and all(c.odds_ratio is not None for c in r.coefficients)
    assert any("multicollinearity" in w.lower() for w in r.warnings)
    single = regression_analysis(pd.DataFrame({"y": y, "x": x}), "y", ["x"])
    [c] = single.coefficients
    assert c.or_ci[0] < np.exp(0.8) < c.or_ci[1]

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from adsci.analytics.stats import association_test, compare_groups, holm_adjust

CAUSAL = ("causes", "caused", "drives", "driven by", "leads to", "results in", "because of")


def test_west_vs_rest_aov_is_significant(orders):
    df = orders.assign(segment=np.where(orders["region"] == "West", "West", "Other"))
    r = compare_groups(df, "revenue", "segment")
    assert r.test in {"Welch t-test", "Mann-Whitney U"}
    assert r.p_value < 0.001
    assert r.groups["West"].mean > r.groups["Other"].mean
    assert r.effect_size is not None and r.effect_size_name
    assert r.ci is not None


def test_region_vs_churn_matches_ground_truth(customers, truth):
    r = association_test(customers, "region", "churned")
    assert r.test == "Chi-square test of independence"
    assert r.p_value == pytest.approx(truth["region_churn_p_value"], abs=1e-9)
    assert r.p_value > 0.05 and r.effect_size_name == "Cramér's V"
    assert "not statistically significant" in r.interpretation


def test_normal_equal_variance_uses_student():
    rng = np.random.default_rng(1)
    df = pd.DataFrame({"g": ["a"] * 200 + ["b"] * 200, "v": np.r_[rng.normal(0, 1, 200), rng.normal(0.5, 1, 200)]})
    r = compare_groups(df, "v", "g")
    assert r.test == "Student t-test" and r.effect_size_name == "Cohen's d"
    assert any(a.name == "normality" and a.passed for a in r.assumptions)


def test_skewed_data_uses_mann_whitney():
    rng = np.random.default_rng(2)
    df = pd.DataFrame({"g": ["a"] * 200 + ["b"] * 200, "v": np.r_[rng.lognormal(0, 1.5, 200), rng.lognormal(0.3, 1.5, 200)]})
    r = compare_groups(df, "v", "g")
    assert r.test == "Mann-Whitney U" and r.effect_size_name == "rank-biserial correlation"


def test_three_groups_with_posthoc(customers):
    r = compare_groups(customers, "monthly_spend", "plan")
    assert r.test in {"One-way ANOVA", "Welch ANOVA", "Kruskal-Wallis H"}
    assert r.p_value < 0.001 and len(r.posthoc) == 3
    assert all(0 <= p.p_adjusted <= 1 for p in r.posthoc)


def test_small_sample_warning():
    df = pd.DataFrame({"g": ["a"] * 8 + ["b"] * 30, "v": list(range(8)) + list(range(30))})
    r = compare_groups(df, "v", "g")
    assert any("small sample" in w.lower() for w in r.warnings)


def test_numeric_association_spearman_for_skewed(customers):
    r = association_test(customers, "last_login_days", "support_tickets")
    assert r.test in {"Pearson correlation", "Spearman correlation"}
    assert r.ci is not None and -1 <= r.ci[0] <= r.ci[1] <= 1


def test_numeric_vs_categorical_delegates_to_group_comparison(customers):
    r = association_test(customers, "last_login_days", "churned")
    assert r.test in {"Welch t-test", "Mann-Whitney U", "Student t-test"} and r.p_value < 0.001


@pytest.mark.parametrize("fn,args", [(compare_groups, ("v", "g")), (association_test, ("v", "g"))])
def test_interpretation_never_causal(fn, args):
    rng = np.random.default_rng(3)
    df = pd.DataFrame({"g": rng.choice(["a", "b"], 300), "v": rng.normal(size=300)})
    text = fn(df, *args).interpretation.lower()
    assert not any(c in text for c in CAUSAL)


def test_too_many_groups_is_refused_with_guidance():
    df = pd.DataFrame({"g": [f"id{i}" for i in range(400)] * 3, "v": np.arange(1200, dtype=float)})
    with pytest.raises(ValueError, match="too many groups"):
        compare_groups(df, "v", "g")


@pytest.mark.parametrize("seed", range(20))
def test_holm_adjust_matches_statsmodels(seed):
    from statsmodels.stats.multitest import multipletests

    rng = np.random.default_rng(seed)
    p = rng.uniform(0, 0.2, size=rng.integers(1, 12))
    if seed % 4 == 0:
        p[: len(p) // 2] = p[0]  # ties
    np.testing.assert_allclose(holm_adjust(p), multipletests(p, method="holm")[1], rtol=0, atol=1e-12)


def test_holm_adjust_empty():
    assert holm_adjust([]).size == 0


def test_perfect_2x2_association_has_cramers_v_of_one():
    df = pd.DataFrame({"a": ["x"] * 50 + ["y"] * 50, "b": ["p"] * 50 + ["q"] * 50})
    assert association_test(df, "a", "b").effect_size == pytest.approx(1.0)


def test_high_cardinality_association_is_refused():
    rng = np.random.default_rng(0)
    df = pd.DataFrame({"a": rng.integers(0, 3000, 3000).astype(str), "b": rng.integers(0, 3000, 3000).astype(str)})
    with pytest.raises(ValueError, match="too many categories"):
        association_test(df, "a", "b")


def test_large_skewed_samples_use_a_test_of_means_when_cochran_allows():
    # Mildly skewed (gamma, skew ~0.6) with n = 400 per group: the CLT applies, so the means are compared and the
    # reported CI is the CI of the mean difference the test is about.
    rng = np.random.default_rng(4)
    df = pd.DataFrame({"g": ["a"] * 400 + ["b"] * 400, "v": np.r_[rng.gamma(10, 1, 400), rng.gamma(10, 1.1, 400)]})
    r = compare_groups(df, "v", "g")
    assert r.test in {"Student t-test", "Welch t-test"}
    assert "mean difference" in r.ci_label


def test_mann_whitney_reports_a_matching_hodges_lehmann_ci():
    rng = np.random.default_rng(5)
    a, b = rng.lognormal(0, 1.5, 25) + 3, rng.lognormal(0, 1.5, 25)
    r = compare_groups(pd.DataFrame({"g": ["a"] * 25 + ["b"] * 25, "v": np.r_[a, b]}), "v", "g")
    assert r.test == "Mann-Whitney U" and "Hodges-Lehmann" in r.ci_label
    lo, hi = r.ci
    assert lo < hi and (lo > 0) == (r.p_value < 0.05)  # the CI excludes 0 exactly when the test is significant
    assert "median" in r.interpretation


def test_hodges_lehmann_recovers_a_pure_shift():
    from adsci.analytics.stats import hodges_lehmann

    rng = np.random.default_rng(6)
    base = rng.exponential(1, 4000)
    est, lo, hi = hodges_lehmann(base[:2000] + 2.0, base[2000:])
    assert lo < 2.0 < hi and est == pytest.approx(2.0, abs=0.1)


def test_kruskal_uses_dunn_posthoc():
    rng = np.random.default_rng(7)
    df = pd.DataFrame({"g": np.repeat(["a", "b", "c"], 20),
                       "v": np.r_[rng.lognormal(0, 1.5, 20), rng.lognormal(0, 1.5, 20), rng.lognormal(2.5, 1.5, 20)]})
    r = compare_groups(df, "v", "g")
    assert r.test == "Kruskal-Wallis H"
    assert {p.method for p in r.posthoc} == {"Dunn's test"}
    sig = {(p.a, p.b) for p in r.posthoc if p.p_adjusted < 0.05}
    assert ("a", "c") in sig and ("b", "c") in sig and ("a", "b") not in sig


def test_dunn_matches_reference_values():
    # Dunn (1964) z for two groups with no ties equals the mean-rank difference over its standard error.
    from adsci.analytics.stats import dunn_test

    groups = {"x": np.array([1.0, 2, 3, 4]), "y": np.array([5.0, 6, 7, 8]), "z": np.array([9.0, 10, 11, 12])}
    p = {(a, b): pp for a, b, pp in dunn_test(groups)}
    n = 12
    se = np.sqrt(n * (n + 1) / 12 * (1 / 4 + 1 / 4))
    assert p[("x", "y")] == pytest.approx(2 * stats.norm.sf(4 / se))
    assert p[("x", "z")] == pytest.approx(2 * stats.norm.sf(8 / se))


def test_huge_heavy_tailed_groups_are_not_forced_into_a_t_test():
    rng = np.random.default_rng(19)
    n = 6000
    df = pd.DataFrame({"g": ["a"] * n + ["b"] * n, "v": np.r_[rng.pareto(1.2, n), rng.pareto(1.2, n) * 1.3]})
    assert compare_groups(df, "v", "g").test == "Mann-Whitney U"


def test_binary_values_with_rank_test_get_a_proportion_ci():
    rng = np.random.default_rng(20)
    df = pd.DataFrame({"g": ["a"] * 25 + ["b"] * 25,
                       "v": np.r_[rng.random(25) < 0.6, rng.random(25) < 0.1].astype(float)})
    r = compare_groups(df, "v", "g")
    if r.test == "Mann-Whitney U":
        assert "mean difference" in r.ci_label and r.ci[0] < r.ci[1]

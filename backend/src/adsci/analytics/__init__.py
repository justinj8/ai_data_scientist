"""Pure, deterministic data-science functions used by the agent tools and by exported notebooks.

The package is lazy (PEP 562): importing ``adsci.analytics`` or one light submodule such as
``adsci.analytics.profile`` must not drag in scikit-learn, statsmodels and SciPy, which the app only
needs once a model, test or forecast is actually run. Names load on first attribute access, so
``from adsci.analytics import ab_test`` and ``from adsci.analytics import *`` keep working.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

# Public name -> submodule that defines it.
_EXPORTS: dict[str, str] = {
    "ABTestResult": "experiments",
    "CohortResult": "cohorts",
    "VariantResult": "experiments",
    "WhatIfResult": "scenarios",
    "ab_test": "experiments",
    "bootstrap_ci": "resampling",
    "plan_experiment": "resampling",
    "concentration": "customers",
    "rfm_analysis": "customers",
    "detect_changepoints": "changepoints",
    "funnel": "funnel",
    "survival_analysis": "survival",
    "explain_change": "drivers",
    "regression_analysis": "regression",
    "diff_in_diff": "causal",
    "propensity_weighting": "causal",
    "interrupted_time_series": "causal",
    "association_test": "stats",
    "cohort_retention": "cohorts",
    "compare_groups": "stats",
    "detect_anomalies": "anomalies",
    "forecast_series": "forecasting",
    "profile_frame": "profile",
    "segment": "segmentation",
    "train_and_evaluate": "modeling",
    "what_if": "scenarios",
}

__all__ = [
    "diff_in_diff",
    "propensity_weighting",
    "interrupted_time_series",
    "bootstrap_ci",
    "plan_experiment",
    "concentration",
    "rfm_analysis",
    "detect_changepoints",
    "funnel",
    "survival_analysis",
    "ABTestResult",
    "CohortResult",
    "VariantResult",
    "WhatIfResult",
    "ab_test",
    "association_test",
    "explain_change",
    "regression_analysis",
    "cohort_retention",
    "compare_groups",
    "detect_anomalies",
    "forecast_series",
    "profile_frame",
    "segment",
    "train_and_evaluate",
    "what_if",
]
assert sorted(__all__) == sorted(_EXPORTS)

if TYPE_CHECKING:
    from adsci.analytics.anomalies import detect_anomalies
    from adsci.analytics.causal import diff_in_diff, interrupted_time_series, propensity_weighting
    from adsci.analytics.changepoints import detect_changepoints
    from adsci.analytics.cohorts import CohortResult, cohort_retention
    from adsci.analytics.customers import concentration, rfm_analysis
    from adsci.analytics.drivers import explain_change
    from adsci.analytics.experiments import ABTestResult, VariantResult, ab_test
    from adsci.analytics.forecasting import forecast_series
    from adsci.analytics.funnel import funnel
    from adsci.analytics.modeling import train_and_evaluate
    from adsci.analytics.profile import profile_frame
    from adsci.analytics.regression import regression_analysis
    from adsci.analytics.resampling import bootstrap_ci, plan_experiment
    from adsci.analytics.scenarios import WhatIfResult, what_if
    from adsci.analytics.segmentation import segment
    from adsci.analytics.stats import association_test, compare_groups
    from adsci.analytics.survival import survival_analysis


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__name__}.{module}"), name)
    globals()[name] = value  # later lookups skip __getattr__
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))

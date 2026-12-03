"""What-if scenarios: change features, re-predict with the best fitted model, and bootstrap the average shift.

The answer is a model prediction, not a causal estimate; the caveat travels with every result.
"""

from __future__ import annotations

from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel

from adsci.analytics.modeling import FittedModel, fit_best, prepare_X

CAVEAT = "Model prediction, not a causal estimate."
_OPS = ("set", "add", "multiply")


class WhatIfResult(BaseModel):
    target: str
    task: Literal["classification", "regression"]
    model_name: str
    n_rows: int
    baseline_mean: float
    scenario_mean: float
    delta: float
    delta_ci: tuple[float, float]
    changes: dict
    caveat: str = CAVEAT


def _validate(df: pd.DataFrame, target: str, features: list[str], changes: dict) -> None:
    if not changes:
        raise ValueError("Provide at least one change, e.g. {'price': {'multiply': 1.1}}.")
    for feat, ops in changes.items():
        if feat == target:
            raise ValueError(f"Cannot change the target '{target}'; change a feature that drives it.")
        if feat not in features:
            raise ValueError(f"Unknown feature '{feat}'. Valid features: {', '.join(features)}.")
        if not isinstance(ops, dict) or len(ops) != 1:
            raise ValueError(f"Feature '{feat}' needs exactly one operation ({', '.join(_OPS)}); got {ops!r}.")
        (op, value), = ops.items()
        if op not in _OPS:
            raise ValueError(f"Unknown operation '{op}' for '{feat}'. Use one of: {', '.join(_OPS)}.")
        numeric = pd.api.types.is_numeric_dtype(df[feat]) or pd.api.types.is_bool_dtype(df[feat])
        if op != "set" and not numeric:
            raise ValueError(f"'{op}' needs a numeric feature, but '{feat}' is not numeric; use 'set'.")
        if numeric and not isinstance(value, (int, float)):
            raise ValueError(f"Feature '{feat}' is numeric; '{op}' needs a number, got {value!r}.")


def _apply(X: pd.DataFrame, changes: dict) -> pd.DataFrame:
    out = X.copy()
    for feat, ops in changes.items():
        (op, value), = ops.items()
        if op == "set":
            out[feat] = value
        elif op == "add":
            out[feat] = out[feat] + value
        else:
            out[feat] = out[feat] * value
    return out


def _predict(fm: FittedModel, X: pd.DataFrame) -> np.ndarray:
    if fm.task == "regression":
        return np.asarray(fm.pipeline.predict(X), dtype=float)
    if fm.positive_class is None:
        raise ValueError("what_if supports binary classification and regression targets only.")
    col = list(fm.pipeline.classes_).index(fm.positive_class)
    return np.asarray(fm.pipeline.predict_proba(X)[:, col], dtype=float)


def what_if(
    df: pd.DataFrame,
    target: str,
    changes: dict[str, dict[Literal["set", "add", "multiply"], float | str]],
    features: list[str] | None = None,
    n_boot: int = 500,
    seed: int = 0,
) -> WhatIfResult:
    if target not in df.columns:
        raise ValueError(f"Target column '{target}' not found.")
    if target in changes:
        raise ValueError(f"Cannot change the target '{target}'; change a feature that drives it.")
    candidates = [c for c in (features or df.columns) if c != target]
    _validate(df, target, candidates, changes)
    # A feature the user asks to change is kept even if the leakage heuristic would drop it.
    fm = fit_best(df, target, features, seed=seed, keep_anyway=frozenset(changes), refit_all=True)
    unusable = [f for f in changes if f not in fm.features]
    if unusable:
        raise ValueError(
            f"Feature(s) {', '.join(unusable)} cannot be used by the model (identifier, constant, "
            f"datetime or high-cardinality). Valid features: {', '.join(fm.features)}."
        )

    data = df.dropna(subset=[target])
    X = prepare_X(data, fm.features)
    base = _predict(fm, X)
    scen = _predict(fm, _apply(X, changes))
    diff = scen - base
    rng = np.random.default_rng(seed)
    n = len(diff)
    boots = np.fromiter((diff[rng.integers(0, n, n)].mean() for _ in range(n_boot)), dtype=float, count=n_boot)
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return WhatIfResult(
        target=target, task=fm.task, model_name=fm.model_name, n_rows=n,
        baseline_mean=float(base.mean()), scenario_mean=float(scen.mean()), delta=float(diff.mean()),
        delta_ci=(float(lo), float(hi)), changes=changes,
    )

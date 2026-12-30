"""Predictive modeling done carefully: baselines, cross-validation, a held-out test set, leakage
checks and permutation importance.

- Date columns become features (year, month, day of week, and a running day count for trend) instead of being
  dropped.
- With ``time_col``, the split respects time: the model trains on the earliest 80% and is tested on the latest 20%,
  and cross-validation uses expanding windows. A shuffled split on dated data lets the model peek at the future.
- Each top feature gets a direction from partial dependence (the average prediction with the feature held low vs
  high), since permutation importance says how much a feature matters but not which way.
- Classification reports a confusion matrix, precision, recall and (binary) the Brier score on the test set."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel
from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyClassifier, DummyRegressor
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    mean_absolute_error,
    precision_score,
    r2_score,
    recall_score,
    roc_auc_score,
    root_mean_squared_error,
)
from sklearn.model_selection import KFold, StratifiedKFold, TimeSeriesSplit, cross_validate, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from adsci.analytics.profile import _as_numeric, semantic_type

Task = Literal["classification", "regression"]
MAX_ROWS = 200_000
MAX_CATEGORIES = 50
DATE_PARTS = ("year", "month", "dayofweek", "days")
_DATE_SEP = "__"
PD_SAMPLE = 2000  # rows used for partial dependence
PD_TOP = 5


class ModelResult(BaseModel):
    name: Literal["baseline", "linear", "gradient_boosting"]
    cv_mean: dict[str, float]
    cv_std: dict[str, float]
    test: dict[str, float]


class FeatureImportance(BaseModel):
    feature: str
    importance: float
    std: float


class FeatureEffect(BaseModel):
    """Partial dependence: the average prediction with ``feature`` set to a low and a high value (numeric), or to
    each of its most common levels (categorical)."""

    feature: str
    kind: Literal["numeric", "categorical"]
    points: list[tuple[str, float]]  # (feature value, average prediction)
    direction: Literal["increases", "decreases", "mixed", "flat"] | None = None
    summary: str


class ModelReport(BaseModel):
    task: Task
    target: str
    primary_metric: str
    n_train: int
    n_test: int
    features_used: list[str]
    baseline: dict[str, float]
    models: list[ModelResult]
    best_model: str
    importances: list[FeatureImportance]
    dropped_features: list[tuple[str, str]]
    class_balance: dict[str, float] | None = None
    split: Literal["random", "time"] = "random"
    time_col: str | None = None
    effects: list[FeatureEffect] = []
    confusion: dict[str, Any] | None = None  # {"labels": [...], "matrix": [[...]]} rows = actual, cols = predicted
    diagnostics: dict[str, float] = {}  # best model on the test set: precision, recall, Brier score
    warnings: list[str] = []


def _whole_numbers(y: pd.Series) -> bool:
    vals = y.dropna().to_numpy(dtype=float)
    return bool(len(vals)) and bool(np.all(np.isfinite(vals))) and bool(np.all(vals == np.round(vals)))


def _infer_task(y: pd.Series) -> Task:
    if pd.api.types.is_bool_dtype(y) or not pd.api.types.is_numeric_dtype(y):
        return "classification"
    # A 0/1 flag often arrives as float (a database driver's NUMERIC, or pandas once the column has a NaN), so
    # judge by the values, not only the dtype: few distinct whole numbers mean classes, not a quantity.
    if y.nunique() <= 10 and (pd.api.types.is_integer_dtype(y) or _whole_numbers(y)):
        return "classification"
    return "regression"


def _date_parts(s: pd.Series) -> list[str]:
    """The date parts worth deriving from a datetime column, given the span and resolution of its values."""
    d = s.dropna()
    if d.empty:
        return []
    span_days = (d.max() - d.min()).days
    parts = ["days"]
    if span_days >= 2 * 365:
        parts.append("year")
    if span_days >= 60:
        parts.append("month")
    if span_days >= 14 and d.dt.normalize().nunique() >= 7:
        parts.append("dayofweek")
    return parts


def _date_part(s: pd.Series, part: str) -> pd.Series:
    s = pd.to_datetime(s, errors="coerce")
    if getattr(s.dt, "tz", None) is not None:
        s = s.dt.tz_convert(None)
    if part == "days":
        return (s - pd.Timestamp("1970-01-01")).dt.total_seconds() / 86400
    return getattr(s.dt, part).astype(float)


def _derived(name: str, df: pd.DataFrame) -> tuple[str, str] | None:
    base, sep, part = name.rpartition(_DATE_SEP)
    if sep and part in DATE_PARTS and base in df.columns and name not in df.columns:
        return base, part
    return None


def expand_dates(df: pd.DataFrame, cols: list[str]) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """Add ``<col>__<part>`` columns for each datetime column in ``cols``; returns the frame and col -> new names."""
    out = df.copy()
    made: dict[str, list[str]] = {}
    for c in cols:
        names = [f"{c}{_DATE_SEP}{p}" for p in _date_parts(pd.to_datetime(df[c], errors="coerce"))]
        for n in names:
            out[n] = _date_part(df[c], n.rpartition(_DATE_SEP)[2])
        if names:
            made[c] = names
    return out, made


def _select_features(
    df: pd.DataFrame, target: str, features: list[str] | None, keep_anyway: frozenset[str] = frozenset(),
    expanded: dict[str, list[str]] | None = None,
) -> tuple[list[str], list[tuple[str, str]]]:
    expanded = expanded or {}
    candidates = [c for c in (features or [c for c in df.columns if not _is_derived_col(c, expanded)]) if c != target]
    for base, names in expanded.items():
        if base in candidates:
            candidates += [n for n in names if n not in candidates]
    keep: list[str] = []
    dropped: list[tuple[str, str]] = []
    y_num = _as_numeric(df[target]) if not pd.api.types.is_string_dtype(df[target]) else None
    for c in candidates:
        s = df[c]
        sem = semantic_type(s)
        if sem == "id":
            dropped.append((c, "identifier"))
        elif s.nunique(dropna=True) <= 1:
            dropped.append((c, "constant"))
        elif sem == "datetime":
            dropped.append((c, "datetime; expanded into date features" if c in expanded else
                            "datetime; derive features (e.g. month, tenure) first"))
        elif sem == "text" or (sem == "categorical" and s.nunique() > MAX_CATEGORIES):
            dropped.append((c, f"high-cardinality text (> {MAX_CATEGORIES} categories)"))
        else:
            if c not in keep_anyway and y_num is not None and sem in ("numeric", "boolean"):
                r = _as_numeric(s).corr(y_num)
                if pd.notna(r) and abs(r) > 0.95:
                    dropped.append((c, f"possible target leakage (r={r:.2f})"))
                    continue
            keep.append(c)
    return keep, dropped


def _is_derived_col(c: str, expanded: dict[str, list[str]]) -> bool:
    return any(c in names for names in expanded.values())


def _preprocessor(df: pd.DataFrame, features: list[str]) -> ColumnTransformer:
    numeric = [c for c in features if pd.api.types.is_numeric_dtype(df[c]) or pd.api.types.is_bool_dtype(df[c])]
    categorical = [c for c in features if c not in numeric]
    return ColumnTransformer(
        [
            ("num", Pipeline([("impute", SimpleImputer(strategy="median")), ("scale", StandardScaler())]), numeric),
            (
                "cat",
                Pipeline([
                    ("impute", SimpleImputer(strategy="most_frequent")),
                    ("onehot", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
                ]),
                categorical,
            ),
        ]
    )


def _test_metrics(task: Task, model, X, y, binary: bool) -> dict[str, float]:
    if task == "regression":
        pred = model.predict(X)
        return {
            "r2": float(r2_score(y, pred)),
            "rmse": float(root_mean_squared_error(y, pred)),
            "mae": float(mean_absolute_error(y, pred)),
        }
    pred = model.predict(X)
    proba = model.predict_proba(X)
    if binary:
        auc = roc_auc_score(y, proba[:, 1])
        f1 = f1_score(y, pred, pos_label=model.classes_[1])
    else:
        auc = roc_auc_score(y, proba, multi_class="ovr", average="weighted", labels=model.classes_)
        f1 = f1_score(y, pred, average="weighted")
    return {"roc_auc": float(auc), "f1": float(f1), "accuracy": float(accuracy_score(y, pred))}


@dataclass
class FittedModel:
    """The best model (refit on every usable row when refit_all=True), plus what is needed to predict with it."""

    pipeline: Pipeline
    task: Task
    features: list[str]
    model_name: str
    positive_class: Any = None
    detail: dict[str, Any] = field(default_factory=dict, repr=False)


def prepare_X(df: pd.DataFrame, features: list[str]) -> pd.DataFrame:
    """Feature frame as the models see it (booleans as floats, date parts derived from their datetime column)."""
    missing = {f: _derived(f, df) for f in features if f not in df.columns}
    if any(v is not None for v in missing.values()):
        df = df.copy()
        for f, src in missing.items():
            if src is not None:
                df[f] = _date_part(df[src[0]], src[1])
    X = df[features].copy()
    for c in X.columns:
        if pd.api.types.is_bool_dtype(X[c]):
            X[c] = X[c].astype(float)
    return X


def fit_best(
    df: pd.DataFrame,
    target: str,
    features: list[str] | None = None,
    task: Task | None = None,
    seed: int = 0,
    keep_anyway: frozenset[str] = frozenset(),
    refit_all: bool = False,
    *,
    cv_folds: int = 5,
    time_col: str | None = None,
    date_features: bool = True,
) -> FittedModel:
    if target not in df.columns:
        raise ValueError(f"Target column '{target}' not found.")
    warns: list[str] = []
    data = df.dropna(subset=[target])
    if time_col is not None:
        if time_col not in data.columns:
            raise ValueError(f"time_col '{time_col}' not found.")
        if pd.api.types.is_numeric_dtype(data[time_col]) or pd.api.types.is_bool_dtype(data[time_col]):
            raise ValueError(f"time_col '{time_col}' must be a date or timestamp column, not a number.")
        when = pd.to_datetime(data[time_col], errors="coerce")
        if when.notna().sum() < 0.9 * len(data):
            raise ValueError(f"time_col '{time_col}' must be a date or timestamp column.")
        data = data.loc[when.notna()].assign(**{time_col: when[when.notna()]})
    if len(data) > MAX_ROWS:
        data = data.sample(MAX_ROWS, random_state=seed)
        warns.append(f"Trained on a random sample of {MAX_ROWS:,} rows.")
    if time_col is not None:
        data = data.sort_values(time_col, kind="stable")
    y = data[target]
    task = task or _infer_task(y)
    expanded: dict[str, list[str]] = {}
    if date_features:
        dt_cols = [c for c in (features or data.columns) if c != target and c in data.columns
                   and semantic_type(data[c]) == "datetime"]
        if dt_cols:
            data, expanded = expand_dates(data, dt_cols)
    used, dropped = _select_features(data, target, features, keep_anyway, expanded)
    if expanded and time_col is None and not features:
        warns.append(
            "Rows are dated but were split at random. If the goal is to predict future rows, pass time_col so the "
            "test set comes after the training data."
        )
    if not used:
        raise ValueError("No usable features remain after dropping identifiers, constants and leakage.")
    X = prepare_X(data, used)

    balance = None
    binary = False
    if task == "classification":
        if pd.api.types.is_float_dtype(y) and _whole_numbers(y):
            y = y.astype("int64")  # class labels "0"/"1", not "0.0"/"1.0"
        y = y.astype(str) if not pd.api.types.is_bool_dtype(y) else y
        counts = y.value_counts(normalize=True)
        balance = {str(k): round(float(v), 6) for k, v in counts.items()}
        binary = len(counts) == 2
        if counts.min() < 0.10:
            warns.append(
                f"Class imbalance: the minority class is {counts.min():.1%} of rows; "
                "prefer ROC-AUC/F1 over accuracy."
            )
        if counts.min() * len(y) < 10:
            raise ValueError("Too few examples of the minority class to train and evaluate a model.")
    if time_col is not None:
        cut = int(round(len(X) * 0.8))
        X_tr, X_te, y_tr, y_te = X.iloc[:cut], X.iloc[cut:], y.iloc[:cut], y.iloc[cut:]
        if task == "classification" and (y_te.nunique() < 2 or y_tr.nunique() < y.nunique()):
            raise ValueError("The latest 20% of rows does not contain every class; a time-based split is not possible.")
        t = data[time_col]
        warns.append(f"Time-based split: trained on rows up to {t.iloc[cut - 1]:%Y-%m-%d}, "
                     f"tested on {t.iloc[cut]:%Y-%m-%d} to {t.iloc[-1]:%Y-%m-%d}.")
    else:
        stratify = y if task == "classification" else None
        X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.2, random_state=seed, stratify=stratify)

    pre = _preprocessor(X, used)
    if task == "classification":
        estimators = {
            "baseline": DummyClassifier(strategy="most_frequent"),
            "linear": LogisticRegression(max_iter=2000),
            "gradient_boosting": HistGradientBoostingClassifier(random_state=seed),
        }
        cv = TimeSeriesSplit(cv_folds) if time_col else StratifiedKFold(cv_folds, shuffle=True, random_state=seed)
        scoring = (
            {"roc_auc": "roc_auc", "f1": "f1", "accuracy": "accuracy"}
            if binary
            else {"roc_auc": "roc_auc_ovr_weighted", "f1": "f1_weighted", "accuracy": "accuracy"}
        )
        if binary and not pd.api.types.is_bool_dtype(y):
            # sklearn's "f1" scorer needs an explicit positive label for string classes.
            from sklearn.metrics import make_scorer

            pos = sorted(y.unique())[1]
            scoring["f1"] = make_scorer(f1_score, pos_label=pos)
        primary = "roc_auc"
    else:
        estimators = {
            "baseline": DummyRegressor(strategy="mean"),
            "linear": Ridge(alpha=1.0),
            "gradient_boosting": HistGradientBoostingRegressor(random_state=seed),
        }
        cv = TimeSeriesSplit(cv_folds) if time_col else KFold(cv_folds, shuffle=True, random_state=seed)
        scoring = {"r2": "r2", "rmse": "neg_root_mean_squared_error", "mae": "neg_mean_absolute_error"}
        primary = "r2"

    results: list[ModelResult] = []
    fitted: dict[str, Pipeline] = {}
    for name, est in estimators.items():
        pipe = Pipeline([("pre", pre), ("model", est)])
        cvr = cross_validate(pipe, X_tr, y_tr, cv=cv, scoring=scoring)
        cv_mean, cv_std = {}, {}
        for metric in scoring:
            vals = np.asarray(cvr[f"test_{metric}"], dtype=float)
            if metric in ("rmse", "mae"):
                vals = -vals
            cv_mean[metric] = float(np.nanmean(vals))
            cv_std[metric] = float(np.nanstd(vals))
        pipe.fit(X_tr, y_tr)
        fitted[name] = pipe
        results.append(
            ModelResult(name=name, cv_mean=cv_mean, cv_std=cv_std, test=_test_metrics(task, pipe, X_te, y_te, binary))
        )

    best = max((r for r in results if r.name != "baseline"), key=lambda r: r.cv_mean[primary])
    baseline = next(r for r in results if r.name == "baseline").test

    if refit_all:
        # Fresh clones: refitting the originals would mutate the pipelines train_and_evaluate still uses.
        final = Pipeline([("pre", clone(_preprocessor(X, used))), ("model", clone(estimators[best.name]))])
        final.fit(X, y)
    else:
        final = fitted[best.name]
    return FittedModel(
        pipeline=final, task=task, features=used, model_name=best.name,
        positive_class=final.classes_[1] if binary else None,
        detail=dict(
            fitted=fitted, results=results, best=best, baseline=baseline, primary=primary, scoring=scoring,
            X_tr=X_tr, X_te=X_te, y_te=y_te, dropped=dropped, balance=balance, warns=warns, binary=binary,
        ),
    )


def _predict_score(pipe: Pipeline, X: pd.DataFrame, task: Task, positive) -> np.ndarray:
    if task == "regression":
        return np.asarray(pipe.predict(X), dtype=float)
    proba = pipe.predict_proba(X)
    if positive is not None:
        return proba[:, list(pipe.classes_).index(positive)]
    return proba.max(axis=1)  # multiclass: confidence in the predicted class


def _fmt_val(v) -> str:
    return f"{v:.4g}" if isinstance(v, (int, float, np.floating, np.integer)) else str(v)


def feature_effects(
    pipe: Pipeline, X: pd.DataFrame, features: list[str], task: Task, positive, target: str, seed: int = 0
) -> list[FeatureEffect]:
    """Partial dependence for each feature: hold it at a low and a high value (10th / 90th percentile) or at each of
    its top levels for every row, and average the model's predictions."""
    if task == "classification" and positive is None:
        return []  # a multiclass "probability of the predicted class" has no single direction
    Xs = X.sample(min(len(X), PD_SAMPLE), random_state=seed) if len(X) > PD_SAMPLE else X
    what = f"P({target}={positive})" if task == "classification" else f"predicted {target}"
    out: list[FeatureEffect] = []
    for f in features:
        col = Xs[f]
        numeric = pd.api.types.is_numeric_dtype(col) and col.nunique() > 2
        if numeric:
            lo, mid, hi = (float(v) for v in col.quantile([0.1, 0.5, 0.9]))
            if lo == hi:
                continue
            values = [lo, mid, hi]
        else:
            values = list(col.value_counts().index[:6])
            if len(values) < 2:
                continue
        points = []
        for v in values:
            Xv = Xs.copy()
            Xv[f] = v
            points.append((v, float(_predict_score(pipe, Xv, task, positive).mean())))
        preds = [p for _, p in points]
        spread = max(preds) - min(preds)
        scale = abs(float(np.mean(preds))) or 1.0
        if numeric:
            if spread < 0.01 * scale:
                direction = "flat"
            elif preds[0] <= preds[1] <= preds[2]:
                direction = "increases"
            elif preds[0] >= preds[1] >= preds[2]:
                direction = "decreases"
            else:
                direction = "mixed"
            verb = {"increases": "rises", "decreases": "falls", "mixed": "changes non-monotonically",
                    "flat": "barely changes"}[direction]
            summary = (f"Holding other features fixed, {what} {verb} from {_fmt_val(preds[0])} at {f}={_fmt_val(lo)} "
                       f"(10th percentile) to {_fmt_val(preds[2])} at {f}={_fmt_val(hi)} (90th percentile).")
        else:
            direction = None
            ranked = sorted(points, key=lambda t: -t[1])
            summary = (f"Holding other features fixed, {what} is highest for {f}={ranked[0][0]} ({_fmt_val(ranked[0][1])}) "
                       f"and lowest for {f}={ranked[-1][0]} ({_fmt_val(ranked[-1][1])}).")
        out.append(FeatureEffect(
            feature=f, kind="numeric" if numeric else "categorical",
            points=[(_fmt_val(v), p) for v, p in points], direction=direction, summary=summary,
        ))
    return out


def _confusion(pipe: Pipeline, X: pd.DataFrame, y: pd.Series, binary: bool, positive) -> tuple[dict, dict[str, float]]:
    pred = pipe.predict(X)
    labels = list(pipe.classes_)
    cm = confusion_matrix(y, pred, labels=labels)
    extra: dict[str, float] = {}
    if binary:
        extra["precision"] = float(precision_score(y, pred, pos_label=positive, zero_division=0))
        extra["recall"] = float(recall_score(y, pred, pos_label=positive, zero_division=0))
        proba = pipe.predict_proba(X)[:, labels.index(positive)]
        extra["brier"] = float(brier_score_loss((np.asarray(y) == positive).astype(int), proba))
    else:
        extra["precision"] = float(precision_score(y, pred, average="weighted", zero_division=0))
        extra["recall"] = float(recall_score(y, pred, average="weighted", zero_division=0))
    return {"labels": [str(v) for v in labels], "matrix": cm.tolist()}, extra


def train_and_evaluate(
    df: pd.DataFrame,
    target: str,
    features: list[str] | None = None,
    task: Task | None = None,
    seed: int = 0,
    *,
    cv_folds: int = 5,
    perm_repeats: int = 10,
    time_col: str | None = None,
    date_features: bool = True,
    effects: bool = True,
) -> ModelReport:
    """Fit and compare the models. ``cv_folds`` and ``perm_repeats`` default to the full treatment the train_model
    tool promises; the automatic briefing passes lighter values (it only needs the ranking, and runs unasked)."""
    fm = fit_best(df, target, features, task, seed, cv_folds=cv_folds, time_col=time_col, date_features=date_features)
    d = fm.detail
    best, baseline, primary, warns = d["best"], d["baseline"], d["primary"], d["warns"]
    used, X_te, y_te = fm.features, d["X_te"], d["y_te"]
    if best.test[primary] <= baseline[primary] + 0.01:
        warns.append("The best model barely beats the baseline; these features carry little predictive signal.")

    perm = permutation_importance(
        d["fitted"][best.name], X_te, y_te, n_repeats=perm_repeats, random_state=seed, scoring=d["scoring"][primary]
    )
    importances = sorted(
        (
            FeatureImportance(feature=f, importance=float(m), std=float(s))
            for f, m, s in zip(used, perm.importances_mean, perm.importances_std, strict=True)
        ),
        key=lambda i: -i.importance,
    )
    pipe = d["fitted"][best.name]
    confusion, extra = None, {}
    if fm.task == "classification":
        confusion, extra = _confusion(pipe, X_te, y_te, d["binary"], fm.positive_class)
    fx: list[FeatureEffect] = []
    if effects:
        top = [i.feature for i in importances if i.importance > 0][:PD_TOP]
        fx = feature_effects(pipe, X_te, top, fm.task, fm.positive_class, target, seed)
    return ModelReport(
        task=fm.task, target=target, primary_metric=primary, n_train=len(d["X_tr"]), n_test=len(X_te),
        features_used=used, baseline=baseline, models=d["results"], best_model=best.name,
        importances=importances, dropped_features=d["dropped"], class_balance=d["balance"],
        split="time" if time_col else "random", time_col=time_col, effects=fx, confusion=confusion, diagnostics=extra,
        warnings=warns,
    )

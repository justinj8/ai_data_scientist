"""Customer/record segmentation with k-means, choosing k by silhouette score.

Unusable features (non-numeric, all-missing, constant) are dropped with a note instead of crashing. On large
tables, k is chosen on a random sample (the silhouette needs only the cluster structure, which a sample keeps), and
only the chosen k is fit on every row."""

from __future__ import annotations

import numpy as np
import pandas as pd
from pydantic import BaseModel
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

SILHOUETTE_SAMPLE = 5000
K_SEARCH_SAMPLE = 10_000


class ClusterProfile(BaseModel):
    cluster: int
    size: int
    share: float
    means: dict[str, float]
    distinguishing: list[str]


class SegmentReport(BaseModel):
    k: int
    silhouette: float
    silhouette_by_k: dict[int, float]
    features: list[str]
    dropped_features: list[tuple[str, str]] = []
    log_transformed: list[str]
    profiles: list[ClusterProfile]
    labels: list[int]
    warnings: list[str] = []


def segment(
    df: pd.DataFrame,
    features: list[str],
    k: int | None = None,
    k_range: tuple[int, int] = (2, 8),
    seed: int = 0,
) -> SegmentReport:
    usable, dropped = [], []
    for c in dict.fromkeys(features):
        if c not in df.columns:
            raise ValueError(f"Column '{c}' not found.")
        s = df[c]
        if s.notna().sum() == 0:
            dropped.append((c, "all values missing"))
            continue
        if pd.api.types.is_datetime64_any_dtype(s) or isinstance(s.dtype, pd.PeriodDtype):
            dropped.append((c, "date; derive a numeric feature such as days since signup first"))
            continue
        if pd.api.types.is_bool_dtype(s):
            s = s.astype(float)
        if not pd.api.types.is_numeric_dtype(s):
            num = pd.to_numeric(s, errors="coerce")
            if num.notna().sum() < 0.9 * s.notna().sum() or num.notna().sum() == 0:
                dropped.append((c, "not numeric; encode it or segment within each of its values"))
                continue
            s = num
        if s.nunique(dropna=True) <= 1:
            dropped.append((c, "constant"))
        else:
            usable.append(c)
    if not usable:
        raise ValueError("No usable numeric features: " + "; ".join(f"{c} ({why})" for c, why in dropped))
    features = usable
    X = df[features].apply(lambda col: pd.to_numeric(col, errors="coerce")).astype(float)
    X = X.replace([np.inf, -np.inf], np.nan)
    X = X.fillna(X.median())
    if k is not None and k >= len(X):
        raise ValueError(f"k={k} needs more than {k} rows; there are {len(X)}.")
    if len(X) < 4:
        raise ValueError("Segmentation needs at least 4 rows.")
    # Log-transform heavily right-skewed non-negative features so they don't dominate distances.
    logged = [c for c in features if X[c].min() >= 0 and X[c].skew() > 1]
    Xt = X.copy()
    for c in logged:
        Xt[c] = np.log1p(Xt[c])
    Z = StandardScaler().fit_transform(Xt)
    rng = np.random.default_rng(seed)
    search = rng.choice(len(Z), min(len(Z), K_SEARCH_SAMPLE), replace=False)
    Zs = Z[search]
    sample = rng.choice(len(Zs), min(len(Zs), SILHOUETTE_SAMPLE), replace=False)

    def fit(kk: int, data: np.ndarray):
        return KMeans(n_clusters=kk, n_init=10, random_state=seed).fit(data)

    scores: dict[int, float] = {}
    models: dict[int, KMeans] = {}
    ks = [k] if k else list(range(k_range[0], min(k_range[1], len(Z) - 1) + 1))
    for kk in ks:
        m = models[kk] = fit(kk, Zs)
        labels_s = m.labels_[sample]
        scores[kk] = float(silhouette_score(Zs[sample], labels_s)) if len(set(labels_s)) > 1 else -1.0
    best_k = k or max(scores, key=scores.get)
    if len(Z) > len(Zs):
        # One refinement pass on every row, started from the sample's centroids (no need for 10 fresh starts).
        labels = KMeans(n_clusters=best_k, init=models[best_k].cluster_centers_, n_init=1, random_state=seed).fit(Z).labels_
    else:
        labels = models[best_k].labels_
    overall_mean, overall_std = X.mean(), X.std().replace(0, 1)
    profiles = []
    for c in range(best_k):
        members = X[labels == c]
        z = ((members.mean() - overall_mean) / overall_std).sort_values(key=np.abs, ascending=False)
        profiles.append(ClusterProfile(
            cluster=c, size=int(len(members)), share=round(len(members) / len(X), 6),
            means={f: float(members[f].mean()) for f in features},
            distinguishing=[f"{f} {'high' if z[f] > 0 else 'low'} ({z[f]:+.1f} sd)" for f in z.index[:3]],
        ))
    warns = [f"Dropped {c}: {why}." for c, why in dropped]
    if len(Z) > len(Zs):
        warns.append(f"k was chosen on a random sample of {len(Zs):,} rows; the final segments use all {len(Z):,}.")
    if scores[best_k] < 0.25:
        warns.append(f"Weak cluster structure (silhouette {scores[best_k]:.2f}); segments overlap substantially.")
    return SegmentReport(
        k=best_k, silhouette=scores[best_k], silhouette_by_k=scores, features=features, dropped_features=dropped,
        log_transformed=logged,
        profiles=profiles, labels=[int(x) for x in labels], warnings=warns,
    )

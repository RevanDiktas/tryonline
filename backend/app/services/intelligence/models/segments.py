"""
Segments model run: the KMeans description (signals/segments.describe) plus its stability.

Stability: refit KMeans (same k) on B bootstrap resamples, label everyone with each refit, and
compare with the original labels by adjusted Rand index. Segments are only shown as stable
(promoted) when the mean ARI >= 0.75; otherwise /segments still answers, flagged unstable.
"""
from __future__ import annotations

import numpy as np

from app.services.intelligence.config import DEFAULT_SETTINGS, Settings
from app.services.intelligence.data import Dataset
from app.services.intelligence.signals.segments import CLUSTER_FEATURES, describe

STABLE_ARI = 0.75


def fit_and_evaluate(ds: Dataset, settings: Settings = DEFAULT_SETTINGS, seed: int = 0, boots: int = 10) -> dict:
    from sklearn.cluster import KMeans
    from sklearn.metrics import adjusted_rand_score
    from sklearn.preprocessing import StandardScaler

    d = describe(ds, settings, seed)
    base = {"shop_domain": ds.shop, "model": "segments", "feature_names": ["height_cm", "size_recommended", "age", "female"]}
    if d is None:
        return {**base, "n_train": 0, "n_valid": 0, "metrics": {"skipped": "too few shoppers with body inputs"},
                "beats_baseline": False, "promoted": False, "params": {}}
    X = d["_X"]; labels = d["_labels"]; k = d["k"]
    Z = StandardScaler().fit_transform(X[:, CLUSTER_FEATURES])
    rng = np.random.default_rng(seed)
    aris = []
    for b in range(boots):
        idx = rng.choice(len(Z), min(len(Z), 3000), replace=True)
        km = KMeans(n_clusters=k, n_init=4, random_state=seed + b + 1).fit(Z[idx])
        aris.append(adjusted_rand_score(labels, km.predict(Z)))
    ari = float(np.mean(aris))
    stable = ari >= STABLE_ARI
    return {**base, "n_train": d["n"], "n_valid": d["n"],
            "metrics": {"k": k, "silhouette": d["silhouette"], "ari_mean": round(ari, 4),
                        "ari_min": round(float(np.min(aris)), 4), "stable": stable, "segments": d["segments"]},
            "beats_baseline": stable, "promoted": stable,
            "params": {"k_range": [2, 6], "chosen_by": "silhouette", "bootstraps": boots, "stable_ari": STABLE_ARI}}

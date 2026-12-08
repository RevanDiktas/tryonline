"""
Size-demand forecast per product x size: what share of the next period's units each size takes.

Time split: train on the first 2/3 of the window, score the shares actually sold in the last
1/3. Candidates:
  naive          last period's sold shares (the final third of the training part)
  size_demand    Dirichlet posterior: prior = brand-wide size curve (20 units) + every sold unit
                 in training + body-input demand (size recommendations) in training, which is
                 not censored by stock-outs
Metric: mean absolute error of shares, weighted by each product's held-out volume.
Promoted if it beats naive on MAE.
"""
from __future__ import annotations

from collections import Counter, defaultdict

import numpy as np

from app.services.intelligence.config import DEFAULT_SETTINGS, Settings
from app.services.intelligence.data import Dataset, norm_size

BODY_WEIGHT = 0.5      # a size check is worth half a sold unit as demand evidence
PRIOR_UNITS = 20.0
MIN_TEST_UNITS = 20


def fit_and_evaluate(ds: Dataset, settings: Settings = DEFAULT_SETTINGS) -> dict:
    lines = [l for l in ds.web_lines if l.get("size_bought") and l.get("ordered_at")]
    span = ds.window_end - ds.window_start
    t_train = ds.window_start + span * (2 / 3)
    t_last = ds.window_start + span * (4 / 9)
    train = [l for l in lines if l["ordered_at"] < t_train]
    test = [l for l in lines if l["ordered_at"] >= t_train]
    base = {"shop_domain": ds.shop, "model": "size_demand", "n_train": len(train), "n_valid": len(test),
            "params": {"split": "time", "train_until": t_train.date().isoformat(), "naive": "last third of training",
                       "body_weight": BODY_WEIGHT, "prior_units": PRIOR_UNITS}, "feature_names": []}
    brand = Counter(l["size_bought"] for l in train)
    if not brand or not test:
        return {**base, "metrics": {"skipped": "too little sized order data"}, "beats_baseline": False, "promoted": False}
    sizes = sorted(set(brand) | {l["size_bought"] for l in test})
    bvec = np.array([brand.get(s, 0) for s in sizes], float) + 0.5
    bvec /= bvec.sum()
    body = defaultdict(Counter)
    for s in ds.sessions:
        if s.get("size_recommended") and s.get("created_at") and s["created_at"] < t_train:
            body[s["product_id"]][norm_size(s["size_recommended"])] += 1
    tr = defaultdict(Counter); last = defaultdict(Counter); te = defaultdict(Counter)
    for l in train:
        tr[l["product_id"]][l["size_bought"]] += 1
        if l["ordered_at"] >= t_last:
            last[l["product_id"]][l["size_bought"]] += 1
    for l in test:
        te[l["product_id"]][l["size_bought"]] += 1
    err_m, err_n, w = [], [], []
    for pid, c in te.items():
        n = sum(c.values())
        if n < MIN_TEST_UNITS:
            continue
        truth = np.array([c.get(s, 0) for s in sizes], float) / n
        lv = np.array([last[pid].get(s, 0) for s in sizes], float)
        naive = lv / lv.sum() if lv.sum() else bvec
        alpha = bvec * PRIOR_UNITS + np.array([tr[pid].get(s, 0) for s in sizes], float) \
            + BODY_WEIGHT * np.array([body[pid].get(s, 0) for s in sizes], float)
        model = alpha / alpha.sum()
        err_m.append(np.abs(model - truth).mean()); err_n.append(np.abs(naive - truth).mean()); w.append(n)
    if not w:
        return {**base, "metrics": {"skipped": f"no product with {MIN_TEST_UNITS}+ held-out units"},
                "beats_baseline": False, "promoted": False}
    w = np.array(w, float)
    mae_m = float(np.average(err_m, weights=w)); mae_n = float(np.average(err_n, weights=w))
    beats = mae_m < mae_n
    return {**base, "metrics": {"mae": round(mae_m, 5), "baseline_naive_mae": round(mae_n, 5),
                                "improvement": round(1 - mae_m / mae_n, 4) if mae_n else None,
                                "products_scored": int(len(w))},
            "beats_baseline": beats, "promoted": beats}

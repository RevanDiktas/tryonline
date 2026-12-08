"""
Return risk per order line: will this line come back?

Candidates, all fitted on the EARLIER part of the window and scored on the LATER part (a
time split: the model is judged on orders it could not have seen, the way it will be used):
  baseline_brand          the brand's return rate
  baseline_product_size   product x size rate, shrunk to the product rate, shrunk to the brand
  return_risk_gbm         sklearn HistGradientBoostingClassifier
  return_risk_mlp         sklearn MLPClassifier (small: 32-16), one-hot + scaled inputs
Metrics on the held-out window: AUC, Brier, log-loss, expected calibration error (10 bins),
calibration slope / intercept. The best baseline is chosen on the tail of training, not on the
held-out window. A model is promoted only if it beats that baseline on
log-loss and Brier, its order-clustered paired-bootstrap gain passes Holm's correction over the
two candidates (alpha 0.05, one-sided), and
it is calibrated (ECE no worse than the best baseline's + 0.01).

Labels: lines must be older than the return window (right-censoring). Lines attributed only by
inference (backfill, attribution='inferred') are EXCLUDED from labels by default: their joined
body/recommendation features may belong to someone else (contract note f). Set
include_inferred=True to down-weight them by attribution_confidence instead.
No pooled cross-brand models: every run is one shop's data (contract 0.9).
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

from app.services.intelligence.config import DEFAULT_SETTINGS, Settings
from app.services.intelligence.data import Dataset, age_index, size_sort_key
from app.services.intelligence.signals.base import returned

# No BMI or any health index (GDPR, 2026-12-05): body inputs enter as given, for fit only.
NUM = ["size_index", "size_delta", "has_rec", "is_bracketed", "price", "height_cm", "weight_kg",
       "age", "female", "fit_pref", "shape_sum", "attributed"]
CAT = ["product", "device", "country", "category", "size"]
MIN_TRAIN = 500
MIN_POS = 50


def features(ds: Dataset, lines: list[dict]) -> tuple[np.ndarray, list[str], dict]:
    cats = {c: {} for c in CAT}
    rows = []
    for l in lines:
        b = ds.body_inputs.get(l.get("session_id") or "") or {}
        si = size_sort_key(l.get("size_bought") or "")[1] if l.get("size_bought") else np.nan
        ri = size_sort_key(l["size_recommended"])[1] if l.get("size_recommended") else np.nan
        h, w = b.get("height_cm"), b.get("weight_kg")
        fp = {"tight": -1.0, "regular": 0.0, "loose": 1.0}.get(b.get("fit_preference"), np.nan)
        shape = b.get("shape") or {}
        a = age_index(b.get("age_band"))
        num = [si, si - ri if not (math.isnan(si) or math.isnan(ri)) else np.nan, float(not math.isnan(ri)),
               float(bool(l.get("is_bracketed"))), ds.price(l["product_id"]),
               float(h) if h else np.nan, float(w) if w else np.nan,
               float(a) if a is not None else np.nan,
               float(b.get("gender") == "female") if b.get("gender") else np.nan, fp,
               float(sum((shape.get(k) or 0) for k in ("chest", "belly", "hips"))) if shape else np.nan,
               float(l.get("attribution") in ("line_property", "cart_session"))]
        p = ds.products.get(l["product_id"]) or {}
        cv = [l["product_id"], l.get("device_class") or "?", l.get("country") or "?", p.get("category") or "?",
              l.get("size_bought") or "?"]
        codes = []
        for c, v in zip(CAT, cv):
            codes.append(cats[c].setdefault(v, len(cats[c])))
        rows.append(num + codes)
    X = np.array(rows, float) if rows else np.zeros((0, len(NUM) + len(CAT)))
    return X, NUM + CAT, cats


def _metrics(y: np.ndarray, p: np.ndarray) -> dict:
    from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score
    p = np.clip(p, 1e-4, 1 - 1e-4)
    out = {"brier": float(brier_score_loss(y, p)), "logloss": float(log_loss(y, p, labels=[0, 1])),
           "auc": float(roc_auc_score(y, p)) if 0 < y.sum() < len(y) else None}
    bins = np.minimum((p * 10).astype(int), 9)
    ece = 0.0
    for b in range(10):
        m = bins == b
        if m.any():
            ece += m.mean() * abs(y[m].mean() - p[m].mean())
    out["ece"] = float(ece)
    # calibration slope / intercept: logistic regression of y on logit(p)
    try:
        from sklearn.linear_model import LogisticRegression
        lg = np.log(p / (1 - p)).reshape(-1, 1)
        if np.std(lg) > 1e-6 and 0 < y.sum() < len(y):
            lr = LogisticRegression(C=1e6).fit(lg, y)
            out["cal_slope"] = float(lr.coef_[0, 0]); out["cal_intercept"] = float(lr.intercept_[0])
    except Exception:
        pass
    return {k: (round(v, 5) if isinstance(v, float) else v) for k, v in out.items()}


def fit_and_evaluate(ds: Dataset, settings: Settings = DEFAULT_SETTINGS, seed: int = 0,
                     include_inferred: bool = False, train_frac: float = 0.7) -> list[dict]:
    """model_runs rows for gbm and mlp (each carrying the baselines' metrics too)."""
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.neural_network import MLPClassifier
    from sklearn.preprocessing import OneHotEncoder, StandardScaler

    lines = [l for l in ds.mature_lines(settings.return_maturity_days) if l.get("product_id")]
    if not include_inferred:
        lines = [l for l in lines if l.get("attribution") != "inferred"]
    lines.sort(key=lambda l: l["ordered_at"])
    weights_all = np.array([float(l.get("attribution_confidence") or 1.0) if l.get("attribution") == "inferred"
                            else 1.0 for l in lines])
    y = np.array([returned(l) for l in lines], int)
    cut = int(len(lines) * train_frac)
    base = {"shop_domain": ds.shop, "n_train": cut, "n_valid": len(lines) - cut,
            "params": {"split": "time", "train_frac": train_frac, "include_inferred": include_inferred,
                       "label": "returned_qty > 0, lines older than the return window"}}
    if cut < MIN_TRAIN or y[:cut].sum() < MIN_POS or (len(lines) - cut) < 100 or y[cut:].sum() < 10:
        return [{**base, "model": "return_risk_gbm", "metrics": {"skipped": "too little labelled data",
                 "need_train_lines": MIN_TRAIN, "need_train_returns": MIN_POS, "have_lines": len(lines),
                 "have_returns": int(y.sum())}, "beats_baseline": False, "promoted": False, "feature_names": []}]
    X, names, cats = features(ds, lines)
    # Drop columns with fewer than two distinct observed values in training (e.g. no body inputs
    # at all, as at La Fam before migration 013): nothing to learn, and HistGradientBoosting
    # cannot bin an all-missing column.
    keep = [j for j in range(X.shape[1]) if len(np.unique(X[:cut, j][~np.isnan(X[:cut, j])])) >= 2]
    X = X[:, keep]
    names = [names[j] for j in keep]
    if not any(n in names for n in NUM + CAT):
        return [{**base, "model": "return_risk_gbm", "metrics": {"skipped": "no informative features"},
                 "beats_baseline": False, "promoted": False, "feature_names": []}]
    Xtr, Xva, ytr, yva = X[:cut], X[cut:], y[:cut], y[cut:]
    wtr = weights_all[:cut]
    split_date = lines[cut]["ordered_at"].date().isoformat()

    # ---- baselines. Which baseline is "best" is decided on the TAIL OF TRAINING (the last 20%
    # of training, by time), never on the held-out window it is then compared on (review #22).
    Xfull, all_names, _ = features(ds, lines)
    pcol, scol = Xfull[:, all_names.index("product")], Xfull[:, all_names.index("size")]

    def ps_model(idx):
        b = y[idx].mean()
        prod_tot: dict = {}; ps_tot: dict = {}
        for i in idx:
            prod_tot.setdefault(pcol[i], [0, 0]); prod_tot[pcol[i]][0] += y[i]; prod_tot[pcol[i]][1] += 1
            k = (pcol[i], scol[i]); ps_tot.setdefault(k, [0, 0]); ps_tot[k][0] += y[i]; ps_tot[k][1] += 1

        def predict(rows):
            out = []
            for i in rows:
                x1, n1 = prod_tot.get(pcol[i], [0, 0])
                pr = (x1 + 20 * b) / (n1 + 20)
                x2, n2 = ps_tot.get((pcol[i], scol[i]), [0, 0])
                out.append((x2 + 20 * pr) / (n2 + 20))
            return np.array(out)
        return b, predict

    tail = int(cut * 0.8)
    fit_idx, tail_idx, va_idx = np.arange(tail), np.arange(tail, cut), np.arange(cut, len(lines))
    b_fit, ps_fit = ps_model(fit_idx)
    tail_scores = {"baseline_brand": _metrics(y[tail_idx], np.full(len(tail_idx), b_fit))["logloss"],
                   "baseline_product_size": _metrics(y[tail_idx], ps_fit(tail_idx))["logloss"]}
    best_name = min(tail_scores, key=tail_scores.get)
    brand, ps_full = ps_model(np.arange(cut))
    pb = np.full(len(yva), brand)
    pps = ps_full(va_idx)
    baselines = {"baseline_brand": _metrics(yva, pb), "baseline_product_size": _metrics(yva, pps)}
    best = baselines[best_name]

    runs = []
    cat_mask = [n in CAT for n in names]
    gbm = HistGradientBoostingClassifier(
        categorical_features=cat_mask, max_iter=300, learning_rate=0.05, max_leaf_nodes=15,
        min_samples_leaf=40, l2_regularization=1.0, early_stopping=True, validation_fraction=0.15,
        random_state=seed)
    gbm.fit(Xtr, ytr, sample_weight=wtr)
    p_gbm = gbm.predict_proba(Xva)[:, 1]

    # MLP: impute numeric (median + missing flags), one-hot categoricals, scale
    num_idx = [names.index(n) for n in NUM if n in names]
    cat_idx = [names.index(n) for n in CAT if n in names]
    med = np.nanmedian(Xtr[:, num_idx], axis=0)
    med = np.where(np.isnan(med), 0.0, med)
    miss_cols = np.isnan(Xtr[:, num_idx]).any(0)
    enc = (OneHotEncoder(handle_unknown="ignore", min_frequency=20, sparse_output=False).fit(Xtr[:, cat_idx])
           if cat_idx else None)

    def design(Xs):
        N = Xs[:, num_idx].copy()
        miss = np.isnan(N)[:, miss_cols].astype(float)
        N = np.where(np.isnan(N), med, N)
        C = enc.transform(Xs[:, cat_idx]) if enc is not None else np.zeros((len(Xs), 0))
        return np.hstack([N, miss, C])
    sc = StandardScaler().fit(design(Xtr))
    Ztr, Zva = sc.transform(design(Xtr)), sc.transform(design(Xva))
    mlp = MLPClassifier(hidden_layer_sizes=(32, 16), alpha=1e-3, early_stopping=True, validation_fraction=0.15,
                        max_iter=400, random_state=seed)
    mlp.fit(Ztr, ytr)
    p_mlp = mlp.predict_proba(Zva)[:, 1]

    def row_ll(pp):
        pp = np.clip(pp, 1e-4, 1 - 1e-4)
        return -(yva * np.log(pp) + (1 - yva) * np.log(1 - pp))
    base_ll = row_ll(pps if best_name == "baseline_product_size" else pb)
    # Bootstrap by ORDER: lines of one order (two sizes of a bracketed order...) come back
    # together, so resampling lines would understate the noise (review #22).
    orders = np.array([lines[i]["order_id"] for i in va_idx])
    uniq, inv = np.unique(orders, return_inverse=True)
    rng = np.random.default_rng(seed)
    boot = rng.integers(0, len(uniq), (500, len(uniq)))
    counts = np.bincount(inv, minlength=len(uniq)).astype(float)

    def gain_stats(pp):
        """Order-clustered paired bootstrap of the held-out log-loss gain over the best baseline:
        (90% interval, one-sided p-value of "no gain")."""
        d_order = np.bincount(inv, weights=base_ll - row_ll(pp), minlength=len(uniq))
        means = d_order[boot].sum(1) / counts[boot].sum(1)
        return float(np.quantile(means, 0.05)), float(np.quantile(means, 0.95)), float((means <= 0).mean())

    cand = []
    for name, p, params in (("return_risk_gbm", p_gbm, {"max_iter": 300, "learning_rate": 0.05, "max_leaf_nodes": 15,
                                                          "min_samples_leaf": 40, "l2": 1.0}),
                            ("return_risk_mlp", p_mlp, {"hidden": [32, 16], "alpha": 1e-3})):
        m = _metrics(yva, p)
        lo, hi, pg = gain_stats(p)
        m["logloss_gain_ci90"] = [round(lo, 5), round(hi, 5)]
        m["p_gain"] = round(pg, 4)
        cand.append((name, p, params, m))
    # Two candidates tested against one baseline: Holm at alpha 0.05 (review #22).
    order = sorted(range(len(cand)), key=lambda i: cand[i][3]["p_gain"])
    holm = [False] * len(cand)
    for rank, i in enumerate(order):
        if cand[i][3]["p_gain"] <= 0.05 / (len(cand) - rank):
            holm[i] = True
        else:
            break
    for i, (name, p, params, m) in enumerate(cand):
        beats = m["logloss"] < best["logloss"] and m["brier"] < best["brier"] and holm[i]
        calibrated = m["ece"] <= best["ece"] + 0.01
        runs.append({**base, "model": name,
                     "metrics": {**m, **{f"{b}_{k}": v for b, bm in baselines.items() for k, v in bm.items()},
                                 "best_baseline": best_name, "baseline_selected_on": "train_tail",
                                 "bootstrap_unit": "order", "multiple_testing": "holm", "holm_pass": holm[i],
                                 "calibrated": calibrated, "split_date": split_date,
                                 "valid_return_rate": round(float(yva.mean()), 4)},
                     "beats_baseline": bool(beats), "promoted": False,
                     "params": {**base["params"], **params}, "feature_names": names})
    # promote at most one: the better of the two that beat the baseline and are calibrated
    ok = [r for r in runs if r["beats_baseline"] and r["metrics"]["calibrated"]]
    if ok:
        min(ok, key=lambda r: r["metrics"]["logloss"])["promoted"] = True
    return runs

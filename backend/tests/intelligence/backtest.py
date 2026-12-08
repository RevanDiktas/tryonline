"""Model backtests across seeds: time split, held-out later window.

    python tests/intelligence/backtest.py [--seeds 8]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from app.services.intelligence.models import return_risk, segments, size_demand  # noqa: E402
from app.services.intelligence.synthetic import generate  # noqa: E402


def one(args):
    scenario, seed = args
    ds = generate(scenario, seed=seed)
    rr = return_risk.fit_and_evaluate(ds, seed=seed)
    sd = size_demand.fit_and_evaluate(ds)
    sg = segments.fit_and_evaluate(ds, seed=seed)
    return {"scenario": scenario, "seed": seed, "return_risk": rr, "size_demand": sd, "segments": sg}


def backtest(seeds=8, scenarios=("all", "null")):
    tasks = [(s, k) for s in scenarios for k in range(seeds)]
    with ProcessPoolExecutor(min(8, os.cpu_count() or 1)) as ex:
        return list(ex.map(one, tasks))


def table(res):
    rows = []
    for r in res:
        m = {x["model"]: x for x in r["return_risk"]}
        g, n = m["return_risk_gbm"]["metrics"], m["return_risk_mlp"]["metrics"]
        rows.append({
            "scenario": r["scenario"], "seed": r["seed"],
            "auc_brand": g["baseline_brand_auc"], "auc_ps": g["baseline_product_size_auc"], "auc_gbm": g["auc"],
            "auc_mlp": n["auc"], "ll_ps": g["baseline_product_size_logloss"], "ll_gbm": g["logloss"],
            "ll_mlp": n["logloss"], "brier_ps": g["baseline_product_size_brier"], "brier_gbm": g["brier"],
            "brier_mlp": n["brier"], "ece_gbm": g["ece"], "ece_mlp": n["ece"],
            "promoted": [k for k, v in m.items() if v["promoted"]],
            "mae": r["size_demand"]["metrics"].get("mae"), "mae_naive": r["size_demand"]["metrics"].get("baseline_naive_mae"),
            "sd_promoted": r["size_demand"]["promoted"],
            "ari": r["segments"]["metrics"].get("ari_mean"), "k": r["segments"]["metrics"].get("k"),
        })
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=8)
    a = ap.parse_args()
    rows = table(backtest(a.seeds))
    import numpy as np
    for sc in sorted({r["scenario"] for r in rows}):
        rs = [r for r in rows if r["scenario"] == sc]
        avg = {k: round(float(np.mean([r[k] for r in rs if r[k] is not None])), 4)
               for k in rs[0] if k not in ("scenario", "seed", "promoted", "sd_promoted")}
        prom = {}
        for r in rs:
            for p in r["promoted"] or ["none"]:
                prom[p] = prom.get(p, 0) + 1
        print(sc, json.dumps(avg), "promoted:", prom, "size_demand promoted:", sum(r["sd_promoted"] for r in rs), "/", len(rs))

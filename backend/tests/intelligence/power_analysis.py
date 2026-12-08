"""
Power analysis: how much data a brand needs before each signal is trustworthy.

For each planted pattern (standard effect size, as in synthetic.SCENARIOS) the brand's volume
is scaled (widget sessions / day; outside orders scale with it) and the engine is run over
seeds. For every volume we record recall and the evidence the planted subject had (the same
evidence_n the finding reports). need_n = the subject evidence at the smallest volume where
recall >= 0.8, which is what config.POWER and GET /readiness use.

    python tests/intelligence/power_analysis.py [--seeds 10] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

from app.services.intelligence.signals import run_signals  # noqa: E402
from app.services.intelligence.synthetic import generate  # noqa: E402
from evaluate import _matches, score  # noqa: E402

PATTERNS = {             # kind -> scenario that plants it
    "fit_drift": "runs_small", "chart_mismatch": "chart_offset", "lost_demand": "sold_out",
    "size_curve": "region_curve", "bracketing": "bracketing", "funnel_leak": "device_leak",
    "style_shift": "style_shift", "segment": "segment_returns", "return_hotspot": "simpson",
}
VOLUMES = [10, 20, 40, 80, 150, 300]     # widget sessions per day (the standard world is 150)


def one(args):
    kind, spd, seed = args
    ds = generate(PATTERNS[kind], seed=seed, sessions_per_day=float(spd), outside_lines_per_day=spd * 0.3)
    findings, _, _ = run_signals(ds, seed=seed)
    truth = ds.truth
    items = [it for it in truth["find"] if it["kind"] == kind]
    s = score(ds, findings)
    found = [it for it in s["found"] if it["kind"] == kind]
    ev = []
    for it in items:
        cands = [f for f in findings if _matches(it, f, truth)] or \
                [f for f in findings if f.kind == kind and f.subject_id == it.get("subject_id")]
        if cands:
            ev.append(max(f.evidence_n for f in cands))
    c = ds.counts()
    web = len(ds.web_lines)
    return {"kind": kind, "spd": spd, "seed": seed, "planted": len(items), "found": len(found),
            "evidence": ev, "web_lines": web, "sessions": c["sessions"],
            "orders_via_size_finder": sum(1 for l in ds.web_lines if l.get("session_id") in ds.body_inputs),
            "fp": len(s["fp"])}


def analyse(seeds=10, jobs=8):
    tasks = [(k, v, s) for k in PATTERNS for v in VOLUMES for s in range(seeds)]
    with ProcessPoolExecutor(jobs) as ex:
        res = list(ex.map(one, tasks, chunksize=2))
    table = {}
    for kind in PATTERNS:
        rows = []
        for v in VOLUMES:
            rs = [r for r in res if r["kind"] == kind and r["spd"] == v]
            planted = sum(r["planted"] for r in rs)
            rec = sum(r["found"] for r in rs) / planted if planted else None
            ev = [e for r in rs for e in r["evidence"]]
            rows.append({"sessions_per_day": v, "recall": round(rec, 3) if rec is not None else None,
                         "subject_evidence_median": int(np.median(ev)) if ev else 0,
                         "web_lines_180d": int(np.mean([r["web_lines"] for r in rs])),
                         "orders_via_size_finder_180d": int(np.mean([r["orders_via_size_finder"] for r in rs])),
                         "sessions_180d": int(np.mean([r["sessions"] for r in rs])),
                         "fp_per_run": round(float(np.mean([r["fp"] for r in rs])), 3)})
        ok = next((r for r in rows if r["recall"] is not None and r["recall"] >= 0.8), None)
        table[kind] = {"scenario": PATTERNS[kind], "rows": rows,
                       "need": ok and {"subject_evidence": ok["subject_evidence_median"],
                                       "web_lines_180d": ok["web_lines_180d"],
                                       "orders_via_size_finder_180d": ok["orders_via_size_finder_180d"],
                                       "sessions_180d": ok["sessions_180d"],
                                       "sessions_per_day": ok["sessions_per_day"]}}
    return table


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    t = analyse(a.seeds)
    for kind, d in t.items():
        print(f"\n{kind} ({d['scenario']}) need: {json.dumps(d['need'])}")
        for r in d["rows"]:
            print("   ", json.dumps(r))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(t, fh, indent=1)

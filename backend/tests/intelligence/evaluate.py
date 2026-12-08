"""
Score the engine against the synthetic world's planted truth.

    python tests/intelligence/evaluate.py [--seeds 20] [--scenarios a,b] [--jobs 8] [--verbose]

For every scenario x seed: generate, run the signals, then classify every EMITTED finding:
  TP         matches a planted pattern (kind + subject, or member overlap for segments)
  allowed    a true knock-on of the planted pattern (e.g. a product that runs small also
             has more returns); neither credit nor blame
  FP         anything else, including findings on subjects the scenario forbids (Simpson)
and every planted pattern not found is a miss (FN).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(os.path.dirname(HERE))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from app.services.intelligence.signals import KINDS, run_signals  # noqa: E402
from app.services.intelligence.synthetic import SCENARIOS, generate  # noqa: E402

DEFAULT_SCENARIOS = ["null", "null_small", "null_large", "runs_small", "chart_offset", "sold_out",
                     "region_curve", "bracketing", "device_leak", "style_shift", "segment_returns",
                     "simpson", "small_n"]
NULLS = {"null", "null_small", "null_large"}


def _members_match(f, members: set, min_precision=0.5, min_recall=0.3) -> bool:
    got = f.internal.get("members") or set()
    universe = f.internal.get("universe")
    if universe is not None:
        members = members & universe      # only shoppers the signal could see (those who ordered)
    if not got or not members:
        return False
    inter = len(got & members)
    return inter / len(got) >= min_precision and inter / len(members) >= min_recall


def _matches(item: dict, f, truth: dict) -> bool:
    if item["kind"] != f.kind:
        return False
    if "direction" in item and item["direction"] != f.direction:
        return False
    if "subject_id" in item:
        return f.subject_id == item["subject_id"]
    if "prefix" in item:
        return f.subject_id.startswith(item["prefix"])
    if "suffix" in item:
        return f.subject_id.endswith(item["suffix"]) if item["suffix"] else True
    if "member_rule" in item:
        if item["member_rule"] == "segment_enriched":
            # a leaf that only partly overlaps the planted group but holds it at >= 2x its
            # share of the population: a coarse view of the real effect, not a false one
            got = f.internal.get("members") or set(); uni = f.internal.get("universe") or set()
            mem = (truth.get("segment_members") or set()) & uni
            if not got or not uni or not mem:
                return False
            return (len(got & mem) / len(got)) >= 2 * len(mem) / len(uni)
        key = "segment_members" if item["member_rule"] == "segment_returns" else "bracketing_members"
        return _members_match(f, truth.get(key) or set())
    return "direction" in item


def score(ds, findings) -> dict:
    truth = ds.truth or {"find": [], "allowed": [], "forbidden": []}
    emitted = [f for f in findings if f.emitted]
    small_n = truth.get("scenario") == "small_n"
    res = {"tp": [], "fp": [], "allowed": [], "fn": [], "small_n_violations": []}
    found = [False] * len(truth["find"])
    for f in emitted:
        if any(_matches(it, f, truth) for it in truth.get("forbidden", [])):
            res["fp"].append((f, "forbidden"))
            continue
        hit = [i for i, it in enumerate(truth["find"]) if _matches(it, f, truth)]
        if hit:
            if small_n:
                if f.confidence >= 0.5:
                    res["small_n_violations"].append(f)
                res["allowed"].append(f)
                continue
            for i in hit:
                found[i] = True
            res["tp"].append(f)
        elif any(_matches(it, f, truth) for it in truth.get("allowed", [])):
            res["allowed"].append(f)
        else:
            res["fp"].append((f, "unplanted"))
    if not small_n:
        res["fn"] = [it for it, ok in zip(truth["find"], found) if not ok]
    res["found"] = [it for it, ok in zip(truth["find"], found) if ok]
    return res


def _one(args):
    scenario, seed, overrides = args
    ds = generate(scenario, seed=seed, **(overrides or {}))
    findings, readiness, errors = run_signals(ds, seed=seed)
    s = score(ds, findings)
    cand = {f.key(): f for f in findings}

    def brief(f):
        return {"kind": f.kind, "subject": f.subject_id, "p": f.p_value, "q": f.q_value,
                "conf": round(f.confidence, 3), "direction": f.direction,
                "effect": f.metrics.get("lift_abs", f.metrics.get("tv_distance", f.metrics.get("change"))),
                "n": f.evidence_n, "why_not": f.reject_reason}

    def near(item):
        """Best candidate for a missed truth item, so the log can say WHY it was missed."""
        best = None
        for f in findings:
            if f.kind == item["kind"] and (item.get("subject_id") in (None, f.subject_id)):
                if best is None or (f.p_value or 1) < (best.p_value or 1):
                    best = f
        return brief(best) if best else None

    return {
        "scenario": scenario, "seed": seed, "errors": errors,
        "tp": [(f.kind, f.subject_id) for f in s["tp"]],
        "fp": [dict(brief(f), why=why) for f, why in s["fp"]],
        "allowed": [(f.kind, f.subject_id) for f in s["allowed"]],
        "fn": [dict(it, nearest=near(it)) for it in s["fn"]],
        "found": s["found"],
        "small_n_violations": [brief(f) for f in s["small_n_violations"]],
        "n_tests": sum(1 for f in findings if f.p_value is not None),
        "truth_n": len((ds.truth or {}).get("find", [])),
    }


def evaluate(scenarios=None, seeds=20, jobs=None, overrides=None) -> dict:
    scenarios = scenarios or DEFAULT_SCENARIOS
    tasks = [(sc, seed, (overrides or {}).get(sc)) for sc in scenarios for seed in range(seeds)]
    jobs = jobs or min(8, os.cpu_count() or 1)
    if jobs > 1:
        with ProcessPoolExecutor(jobs) as ex:
            runs = list(ex.map(_one, tasks, chunksize=1))
    else:
        runs = [_one(t) for t in tasks]
    return summarise(runs)


def summarise(runs: list[dict]) -> dict:
    per_kind = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0, "planted": 0})
    per_scn = defaultdict(lambda: {"runs": 0, "tp": 0, "fp": 0, "fn": 0, "planted": 0, "runs_with_fp": 0,
                                   "small_n_violations": 0})
    for r in runs:
        sc = per_scn[r["scenario"]]
        sc["runs"] += 1
        sc["tp"] += len(r["found"]); sc["fp"] += len(r["fp"]); sc["fn"] += len(r["fn"])
        sc["planted"] += len(r["found"]) + len(r["fn"])
        sc["runs_with_fp"] += int(bool(r["fp"]))
        sc["small_n_violations"] += len(r["small_n_violations"])
        for it in r["found"]:
            per_kind[it["kind"]]["tp"] += 1; per_kind[it["kind"]]["planted"] += 1
        for it in r["fn"]:
            per_kind[it["kind"]]["fn"] += 1; per_kind[it["kind"]]["planted"] += 1
        for f in r["fp"]:
            per_kind[f["kind"]]["fp"] += 1
    table = {}
    for k in KINDS:
        d = per_kind[k]
        tp_em = d["tp"]
        table[k] = {**d,
                    "recall": round(d["tp"] / d["planted"], 3) if d["planted"] else None,
                    "precision": round(tp_em / (tp_em + d["fp"]), 3) if (tp_em + d["fp"]) else None,
                    "fdr": round(d["fp"] / (tp_em + d["fp"]), 3) if (tp_em + d["fp"]) else None}
    tot_tp = sum(d["tp"] for d in per_kind.values()); tot_fp = sum(d["fp"] for d in per_kind.values())
    tot_pl = sum(d["planted"] for d in per_kind.values())
    return {"per_kind": table, "per_scenario": dict(per_scn),
            "overall": {"recall": round(tot_tp / tot_pl, 3) if tot_pl else None,
                        "fdr": round(tot_fp / (tot_tp + tot_fp), 3) if (tot_tp + tot_fp) else None,
                        "tp": tot_tp, "fp": tot_fp, "planted": tot_pl},
            "runs": runs}


def print_report(rep: dict, verbose: bool = False) -> None:
    print(f"{'signal':16s} {'planted':>7s} {'TP':>5s} {'FN':>5s} {'FP':>5s} {'recall':>7s} {'precision':>9s}")
    for k, d in rep["per_kind"].items():
        print(f"{k:16s} {d['planted']:7d} {d['tp']:5d} {d['fn']:5d} {d['fp']:5d} "
              f"{str(d['recall']):>7s} {str(d['precision']):>9s}")
    print("overall", rep["overall"])
    print()
    print(f"{'scenario':16s} {'runs':>4s} {'planted':>7s} {'TP':>4s} {'FN':>4s} {'FP':>4s} {'runs w/ FP':>10s} {'smallN>=.5':>10s}")
    for sc, d in rep["per_scenario"].items():
        print(f"{sc:16s} {d['runs']:4d} {d['planted']:7d} {d['tp']:4d} {d['fn']:4d} {d['fp']:4d} "
              f"{d['runs_with_fp']:10d} {d['small_n_violations']:10d}")
    if verbose:
        for r in rep["runs"]:
            for f in r["fp"]:
                print("FP", r["scenario"], r["seed"], json.dumps(f, default=str))
            for it in r["fn"]:
                print("FN", r["scenario"], r["seed"], json.dumps(it, default=str))
            for f in r["small_n_violations"]:
                print("SMALLN", r["scenario"], r["seed"], json.dumps(f, default=str))
            if r["errors"]:
                print("ERR", r["scenario"], r["seed"], r["errors"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--scenarios", default=",".join(DEFAULT_SCENARIOS))
    ap.add_argument("--jobs", type=int, default=None)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--json", default=None, help="write the full report here")
    a = ap.parse_args()
    rep = evaluate(a.scenarios.split(","), a.seeds, a.jobs)
    print_report(rep, a.verbose)
    if a.json:
        with open(a.json, "w") as fh:
            json.dump({k: v for k, v in rep.items()}, fh, default=str, indent=1)

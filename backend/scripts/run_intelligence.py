#!/usr/bin/env python3
"""
Run the intelligence engine for one shop.

    python scripts/run_intelligence.py --shop la-fam-ams.myshopify.com --dry-run
    python scripts/run_intelligence.py --shop x --synthetic all --seed 3 --json
    python scripts/run_intelligence.py --purge          # retention: purge_expired_pipeline_data()

--dry-run          read, compute, print; write nothing (always the case with --synthetic, which
                   uses an in-memory store)
--synthetic NAME   a synthetic brand from app/services/intelligence/synthetic.py SCENARIOS
--json             print the full result as JSON
--no-models        skip model fitting (faster)
--purge            call the retention function from migration 013 (deletes expired rows) and exit
"""
from __future__ import annotations

import argparse
import json
import os
import sys

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)


def _env():
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(BACKEND, ".env"))
    except Exception:
        pass


def _print_human(r: dict) -> None:
    print(f"run {r['run_id']}  shop {r['shop']}  source {r['source']}  window {r['window']['start']}..{r['window']['end']}"
          f"  {'DRY RUN (nothing written)' if r['dry_run'] else 'written'}")
    print("data:", json.dumps(r["counts"]))
    for n in r["notes"]:
        print("note:", n)
    if r["errors"]:
        print("errors:", json.dumps(r["errors"]))
    print(f"\n{r['tests_run']} tests, {len(r['signals'])} findings emitted after FDR")
    for s in r["signals"]:
        m = s["metrics"]
        print(f"  {s['kind']:15s} {s['subject_type']:8s} {s['subject_id']:28s} n={s['evidence_n']:<6d} "
              f"conf={s['confidence']:.2f} q={s['q_value']:.4f}")
    print(f"\n{len(r['actions'])} actions (by priority = impact x confidence)")
    for a in r["actions"]:
        p = a["payload"]
        print(f"  €{a['impact_eur']:>9,.0f} [{p['impact_low_eur']:,.0f}-{p['impact_high_eur']:,.0f}] "
              f"{p['evidence_label']:6s} {a['autonomy_level']:9s} {a['title']}")
        print(f"      {a['rationale']}  ({p['impact_human']}; {p['evidence_text']})")
    if r["rejected_top"]:
        print("\nclosest calls not emitted:")
        for s in r["rejected_top"][:8]:
            print(f"  {s['kind']:15s} {s['subject_id']:28s} p={s['metrics'].get('p_value')!s:.8s} n={s['evidence_n']} -> {s['why']}")
    print("\nmodels:")
    for m in r["model_runs"]:
        mm = m["metrics"]
        keep = {k: mm[k] for k in ("auc", "logloss", "brier", "ece", "best_baseline", "baseline_product_size_auc",
                                   "baseline_product_size_logloss", "mae", "baseline_naive_mae", "k", "ari_mean",
                                   "skipped", "have_lines", "have_returns") if k in mm}
        print(f"  {m['model']:16s} n_train={m.get('n_train')} n_valid={m.get('n_valid')} beats={m['beats_baseline']} "
              f"promoted={m['promoted']} {json.dumps(keep)}")
    print("\nreadiness:")
    for x in r["readiness"]:
        print(f"  {x['kind']:15s} {x['have_n']:>6d}/{x['need_n']:<6d} {x['unit']:28s} {x['unlock_text']}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--shop")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--synthetic", default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-models", action="store_true")
    ap.add_argument("--purge", action="store_true")
    a = ap.parse_args()
    _env()

    if a.purge:
        from app.services.supabase import supabase_service
        res = supabase_service.client.rpc("purge_expired_pipeline_data", {}).execute()
        print(json.dumps({"purged": res.data}))
        return 0
    if not a.shop and not a.synthetic:
        ap.error("--shop is required (or --synthetic)")

    from app.services.intelligence import engine
    from app.services.intelligence.data import SupabaseSource, SyntheticSource
    from app.services.intelligence.store import MemoryStore, SupabaseStore

    if a.synthetic:
        shop = a.shop or "synthetic.myshopify.com"
        src = SyntheticSource(a.synthetic, a.seed)
        store = MemoryStore()
        dry = a.dry_run
    else:
        from app.api.deps import normalize_shop_domain
        shop = normalize_shop_domain(a.shop)
        src = SupabaseSource()
        store = SupabaseStore()
        dry = a.dry_run
    if a.synthetic:
        ds = src.load(shop)
        r = engine.run(shop, src, store=store, dry_run=dry, seed=a.seed, with_models=not a.no_models,
                       now=ds.window_end, dataset=ds)
    else:
        r = engine.run(shop, src, store=None if dry else store, dry_run=dry, seed=a.seed,
                       with_models=not a.no_models)
    r.pop("_findings", None); r.pop("_dataset", None)
    if a.json:
        print(json.dumps(r, default=str, indent=1))
    else:
        _print_human(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

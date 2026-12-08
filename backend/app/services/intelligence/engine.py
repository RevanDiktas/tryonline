"""
One intelligence run for one shop: load -> signals (with FDR) -> actions (money, feedback,
autonomy) -> models -> outcomes of past actions -> shopper stats -> persist (unless dry run).
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.services.intelligence import actions as actions_mod
from app.services.intelligence import outcomes as outcomes_mod
from app.services.intelligence import shopper_stats
from app.services.intelligence.config import DEFAULT_COSTS, DEFAULT_SETTINGS, POWER, Costs, Settings
from app.services.intelligence.data import DataSource, Dataset
from app.services.intelligence.signals import KINDS, run_signals
from app.services.intelligence.signals.base import Readiness

logger = logging.getLogger(__name__)

UNIT_WORDS = {
    "orders_via_size_finder": "orders placed after the size finder",
    "orders_with_return_outcome": "orders with a known return outcome",
    "size_checks": "size checks",
    "shoppers": "shoppers who used the size finder",
    "visits": "visits with the widget",
}



def _round_sig(n: int, sig: int = 2) -> str:
    """1196 -> "1,200", 126 -> "130", 45 -> "45": no false precision in brand-facing copy."""
    if n <= 0:
        return "0"
    from math import floor, log10
    digits = sig - 1 - int(floor(log10(n)))
    return f"{int(round(n, min(digits, 0))):,}"

def readiness_rows(readiness: list[Readiness]) -> list[dict]:
    """GET /readiness: per signal kind, the evidence it has vs what the power analysis asks."""
    have: dict[str, int] = {}
    for r in readiness:
        have[r.kind] = max(have.get(r.kind, 0), int(r.have_n))
    out = []
    for kind in KINDS:
        spec = POWER.get(kind)
        if not spec:
            continue
        h = have.get(kind, 0)
        need = spec["need_n"]
        ready = h >= need
        unit = spec["unit"]
        text = (f"Ready: enough {UNIT_WORDS[unit]} to tell {spec['label'].lower()}." if ready else
                f"about {_round_sig(need - h)} more {UNIT_WORDS[unit]} until we can tell {spec['label'].lower()}.")
        out.append({"kind": kind, "label": spec["label"], "have_n": h, "need_n": need, "unit": unit,
                    "ready": ready, "unlock_text": text})
    return out


def _target_groups(ds: Dataset, settings: Settings, findings, acts) -> list[dict]:
    from app.services.intelligence.signals.segments import describe_group
    by_subject = {f.subject_id: f for f in findings if f.emitted}
    out, seen = [], set()
    for a in acts:
        if a["action_type"] != "target_segment":
            continue
        sid = a["payload"].get("segment_id")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        if sid.startswith("region="):
            region = sid.split("=", 1)[1]
            members = {s["session_id"] for s in ds.sessions if s.get("country") == region}
            g = describe_group(ds, settings, members, sid, f"Shoppers in {region}", "region")
        else:
            f = by_subject.get(sid)
            members = (f.internal.get("members") if f else None) or set()
            g = describe_group(ds, settings, members, sid, a["payload"].get("label") or sid, "return_group")
        if g:
            out.append(g)
    return out


def quick_readiness(ds: Dataset, settings: Settings = DEFAULT_SETTINGS) -> list[dict]:
    """GET /readiness from cheap counts only (no tests, no models): the same per-signal
    readiness functions the signals themselves report, so the two always agree (review #24)."""
    from app.services.intelligence.signals import (
        bracketing, fit, funnel, lost_demand, return_hotspot, segments, size_curve, style_shift)
    ds.drop_minors()
    rows = []
    for mod in (size_curve, fit, return_hotspot, bracketing, lost_demand, segments, funnel, style_shift):
        rows += mod.readiness(ds, settings)
    return readiness_rows(rows)


def run(shop: str, source: DataSource, store=None, dry_run: bool = True,
        settings: Settings = DEFAULT_SETTINGS, costs: Costs = DEFAULT_COSTS, seed: int = 0,
        with_models: bool = True, now: Optional[datetime] = None,
        dataset: Optional[Dataset] = None, run_id: Optional[str] = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    start = now - timedelta(days=settings.window_days)
    ds = dataset or source.load(shop, start, now)
    ds.drop_minors()                       # defensive: the engine never sees a minor
    if not ds.action_history and store is not None:
        try:
            ds.action_history = store.action_history(shop)
        except Exception as exc:
            ds.notes.append(f"action history unavailable: {exc}")
    run_id = run_id or str(uuid.uuid4())
    findings, readiness, errors = run_signals(ds, settings, seed)
    emitted = [f for f in findings if f.emitted]

    chart_lookup = ((lambda pid, direction: store.chart_for_product(shop, pid, ds, direction))
                    if store is not None else None)
    acts = actions_mod.build_all(findings, ds, costs, settings, chart_lookup, history=ds.action_history, now=now)
    acts = actions_mod.apply_feedback(acts, ds.action_history, settings, now)
    for a in acts:
        a["executable"] = bool(store.is_executable(shop, a) if store is not None else False)

    model_runs: list[dict] = []
    segments_desc = None
    if with_models:
        from app.services.intelligence.models import return_risk, segments as seg_model, size_demand
        for name, fn in (("return_risk", lambda: return_risk.fit_and_evaluate(ds, settings, seed)),
                         ("size_demand", lambda: [size_demand.fit_and_evaluate(ds, settings)]),
                         ("segments", lambda: [seg_model.fit_and_evaluate(ds, settings, seed)])):
            try:
                rows = fn()
                for r in rows:
                    r["shop_domain"] = shop          # never pooled (contract 0.9)
                model_runs += rows
                if name == "segments":
                    segments_desc = rows[0]
            except Exception as exc:
                logger.exception("intelligence: model %s failed", name)
                errors[f"model:{name}"] = f"{type(exc).__name__}: {exc}"

    # Outcomes take their before-window from BEFORE each action's detection window (review
    # #21a), which can lie outside this run's window: load further back when needed.
    ds_out = ds
    need_from = outcomes_mod.earliest_needed(ds.action_history, settings)
    if need_from is not None and need_from < ds.window_start and source is not None and dataset is None:
        try:
            ds_out = source.load(shop, need_from, now)
            ds_out.drop_minors()
        except Exception as exc:
            errors["outcomes:load"] = f"{type(exc).__name__}: {exc}"
    outcome_rows = []
    for h in ds.action_history:
        if h.get("status") in ("accepted", "executed"):
            try:
                o = outcomes_mod.measure(h, ds_out, settings, costs, now)
            except Exception as exc:
                errors[f"outcome:{h.get('id')}"] = str(exc)
                o = None
            if o:
                outcome_rows.append({"action_id": h.get("id"), **o})

    # Every group a target_segment action names is on /segments with the same id (item G).
    groups = _target_groups(ds, settings, findings, acts)
    if groups:
        if segments_desc is None:
            segments_desc = {"shop_domain": shop, "model": "segments", "n_train": 0, "n_valid": 0,
                             "metrics": {"segments": [], "stable": False, "skipped": "too few shoppers for clusters"},
                             "beats_baseline": False, "promoted": False, "params": {}, "feature_names": []}
            model_runs.append(segments_desc)
        segments_desc["metrics"]["segments"] = list(segments_desc["metrics"].get("segments") or []) + groups

    stats_rows = shopper_stats.compute(ds)
    result = {
        "run_id": run_id, "shop": shop, "source": ds.source, "dry_run": dry_run,
        "window": {"start": ds.window_start.date().isoformat(), "end": ds.window_end.date().isoformat()},
        "counts": ds.counts(), "notes": ds.notes, "errors": errors,
        "tests_run": sum(1 for f in findings if f.p_value is not None),
        "signals": [dict(f.as_row(), q_value=f.q_value) for f in emitted],
        "rejected_top": [dict(f.as_row(), why=f.reject_reason) for f in
                         sorted([f for f in findings if not f.emitted and f.p_value is not None],
                                key=lambda f: f.p_value)[:15]],
        "actions": acts, "model_runs": model_runs, "outcomes": outcome_rows,
        "readiness": readiness_rows(readiness), "shopper_stats_rows": len(stats_rows),
        "segments": segments_desc,
    }
    if not dry_run and store is not None:
        store.save_run(shop, result, ds, stats_rows)
    result["_findings"] = findings
    result["_dataset"] = ds
    return result

"""
bracketing: who orders the same item in several sizes (and sends all but one back).

Unit = order. Families: product (orders containing it, strata region), region, device, and the
shopper's own answers (age band, gender, fit preference) for orders that came through a session
with body inputs. Body families compare only orders that HAVE body inputs: orders without
them bracket more for an unrelated reason (no size advice), and must not set the baseline.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from app.services.intelligence.config import Settings
from app.services.intelligence.data import Dataset
from app.services.intelligence.signals.base import Finding, Readiness, line_key, returned
from app.services.intelligence.stats import family_counts, row_expected, run_family


def _orders(ds: Dataset, settings: Settings) -> list[dict]:
    by_order: dict[str, dict] = {}
    for l in ds.mature_lines(settings.return_maturity_days):
        o = by_order.setdefault(l["order_id"], {
            "order_id": l["order_id"], "products": set(), "bracketed": False, "country": l.get("country"),
            "device_class": l.get("device_class"), "session_id": None, "lines": 0, "returned": 0,
            "value": 0.0, "line_keys": set()})
        o["line_keys"].add(line_key(l))
        o["products"].add(l["product_id"])
        o["bracketed"] = o["bracketed"] or bool(l.get("is_bracketed"))
        o["session_id"] = o["session_id"] or l.get("session_id")
        o["lines"] += 1
        o["returned"] += returned(l)
        o["value"] += ds.price(l["product_id"])
    return list(by_order.values())


def detect(ds: Dataset, settings: Settings) -> tuple[list[Finding], list[Readiness]]:
    orders = _orders(ds, settings)
    out: list[Finding] = []
    if not orders:
        return out, readiness(ds, settings)
    sess = {s["session_id"]: s for s in ds.sessions}
    y_all = np.array([float(o["bracketed"]) for o in orders])

    def add(subject_type, key_fn, rows_idx, strata_fn, name):
        rows = [orders[i] for i in rows_idx]
        if not rows:
            return
        y = y_all[rows_idx]
        subj = [key_fn(o) for o in rows]; strat = [strata_fn(o) for o in rows]
        tests = run_family(family_counts(subj, strat, y), "greater", settings, settings.min_orders_bracketing, 3.0)
        exp = row_expected(subj, strat, y)
        for key, r in tests.items():
            sel = [o for o in rows if key_fn(o) == key]
            br = [o for o in sel if o["bracketed"]]
            extra_returns = sum(max(o["returned"] - 0, 0) for o in br)
            m = r.as_metrics()
            m.update({"dimension": name, "bracketed_orders": len(br),
                      "returned_lines_in_bracketed_orders": extra_returns,
                      "orders_per_30d": round(ds.per_30d(len(sel)), 2),
                      "avg_line_price_eur": round(float(np.mean([o["value"] / o["lines"] for o in sel])), 2)})
            obs = {}
            for o, yy, ee, sk in zip(rows, y, exp, subj):
                if sk == key:
                    k = len(o["line_keys"]) or 1
                    for lk in o["line_keys"]:
                        obs[lk] = (float(yy) / k, float(ee) / k)
            out.append(Finding(kind="bracketing", subject_type=subject_type, subject_id=key,
                               product_id=key if subject_type == "product" else None, metrics=m,
                               evidence_n=r.n, confidence=r.confidence, p_value=r.p_value,
                               material=r.material, direction="high",
                               internal={"line_ids": set(obs), "line_obs": obs}))

    all_idx = np.arange(len(orders))
    # product: an order counts for each product in it; tested one family per product id
    prod_rows = [(i, p) for i, o in enumerate(orders) for p in o["products"]]
    if prod_rows:
        idx = np.array([i for i, _ in prod_rows])
        pids = [p for _, p in prod_rows]
        pstrat = [orders[i]["country"] for i in idx]
        tests = run_family(family_counts(pids, pstrat, y_all[idx]), "greater", settings, settings.min_orders_bracketing, 3.0)
        pexp = row_expected(pids, pstrat, y_all[idx])
        for key, r in tests.items():
            m = r.as_metrics()
            m.update({"dimension": "product",
                      "orders_per_30d": round(ds.per_30d(r.n), 2),
                      "avg_line_price_eur": round(ds.price(key), 2)})
            obs = {}
            for (i, p), ee in zip(prod_rows, pexp):
                if p == key:
                    o = orders[i]; k = len(o["line_keys"]) or 1
                    for lk in o["line_keys"]:
                        obs[lk] = (float(y_all[i]) / k, float(ee) / k)
            out.append(Finding(kind="bracketing", subject_type="product", subject_id=key, product_id=key,
                               metrics=m, evidence_n=r.n, confidence=r.confidence, p_value=r.p_value,
                               material=r.material, direction="high",
                               internal={"line_ids": set(obs), "line_obs": obs}))
    add("region", lambda o: o["country"], all_idx, lambda o: "all", "region")
    add("device", lambda o: f"device={o['device_class']}" if o["device_class"] else None, all_idx,
        lambda o: o["country"], "device")
    body_idx = np.array([i for i, o in enumerate(orders) if o["session_id"] in ds.body_inputs], int)
    for dim in ("age_band", "gender", "fit_preference"):
        add("segment",
            lambda o, d=dim: f"{d}={ds.body_inputs[o['session_id']].get(d)}"
            if ds.body_inputs[o["session_id"]].get(d) else None,
            body_idx, lambda o: o["country"], dim)
    return out, readiness(ds, settings)


def readiness(ds: Dataset, settings: Settings) -> list[Readiness]:
    orders = {l["order_id"] for l in ds.mature_lines(settings.return_maturity_days)
              if l.get("session_id") in ds.body_inputs}
    return [Readiness("bracketing", len(orders), settings.min_orders_bracketing * 4, "orders",
                      "orders placed after the size finder, so we know who ordered")]

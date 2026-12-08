"""
lost_demand: shoppers who wanted a size the store could not sell them.

  sold_out   sessions whose size was shown as sold out, against sessions of the same product
             that were not: the drop in purchase rate x sessions = lost orders.
  cart_fail  add-to-carts that failed on one product size more than on the rest
             (strata: device, so a device-wide checkout bug is not blamed on one product).
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from app.services.intelligence.config import Settings
from app.services.intelligence.data import Dataset, norm_size
from app.services.intelligence.signals.base import Finding, Readiness
from app.services.intelligence.stats import family_counts, rate_test, rho_with_baseline, run_family


def detect(ds: Dataset, settings: Settings) -> tuple[list[Finding], list[Readiness]]:
    out: list[Finding] = []
    by_pid = defaultdict(list)
    for s in ds.sessions:
        if s.get("product_id"):
            by_pid[s["product_id"]].append(s)
    best = 0
    for pid, ss in by_pid.items():
        so = defaultdict(list)
        for s in ss:
            if s.get("sold_out_size"):
                so[norm_size(s["sold_out_size"])].append(s)
        clean = [s for s in ss if not s.get("sold_out_size")]
        if not clean:
            continue
        p0 = sum(s["purchased"] for s in clean) / len(clean)
        for size, hit in so.items():
            best = max(best, len(hit))
            if len(hit) < settings.min_sessions_lost or p0 <= 0:
                continue
            x = sum(s["purchased"] for s in hit)
            var_e = len(hit) ** 2 * p0 * (1 - p0) / len(clean)
            rho_b = rho_with_baseline(0.0, len(hit), p0, var_e)
            r = rate_test(x, len(hit), p0 * len(hit), rho_b, "less", settings.material_abs_rate / 2,
                          settings.material_rel_rate, settings.prior_n_min, settings.prior_n_max,
                          prior_n=settings.prior_n_min)
            first = min(s["created_at"] for s in hit)
            days = (ds.window_end - first).total_seconds() / 86400
            lost = max(0.0, (p0 - r.rate_shrunk) * len(hit))
            too_brief = days < settings.min_sold_out_days
            days = max(days, float(settings.min_sold_out_days))
            stock = (ds.products.get(pid) or {}).get("stock_by_size", {}).get(size)
            m = r.as_metrics()
            m.update({"mode": "sold_out", "size": size, "sessions_hit": len(hit),
                      "purchase_rate_in_stock": round(p0, 4), "lost_orders": round(lost, 2),
                      "sold_out_days": round(days, 1), "lost_orders_per_30d": round(lost * 30 / days, 2),
                      "current_stock": stock, "unit_price_eur": round(ds.price(pid), 2)})
            m["sold_out_days_observed"] = round((ds.window_end - first).total_seconds() / 86400, 1)
            f = Finding(kind="lost_demand", subject_type="variant", subject_id=f"{pid}:{size}", product_id=pid,
                        metrics=m, evidence_n=len(hit), confidence=r.confidence, p_value=r.p_value,
                        material=r.material and not too_brief, direction="low")
            if too_brief:
                # Review #20: a brief sell-out cannot be extrapolated to a month.
                f.reject_reason = f"sold out for under {settings.min_sold_out_days} days"
            out.append(f)

    carts = [s for s in ds.sessions if s.get("added_to_cart") and s.get("product_id") and s.get("size_selected")]
    if carts:
        y = np.array([float(bool(s.get("cart_fail"))) for s in carts])
        keys = [f"{s['product_id']}:{norm_size(s['size_selected'])}" for s in carts]
        tests = run_family(family_counts(keys, [s.get("device_class") or "?" for s in carts], y),
                           "greater", settings, settings.min_sessions_lost * 3, 3.0, abs_min=0.03, rel_min=1.0)
        for key, r in tests.items():
            pid, size = key.split(":", 1)
            excess = max(0.0, (r.rate_shrunk - r.p0) * r.n)
            m = r.as_metrics()
            m.update({"mode": "cart_fail", "size": size, "excess_failed_carts": round(excess, 2),
                      "excess_failed_per_30d": round(ds.per_30d(excess), 2),
                      "purchase_after_cart": round(float(np.mean([s["purchased"] for s in carts if not s.get("cart_fail")]) or 0), 4),
                      "unit_price_eur": round(ds.price(pid), 2)})
            out.append(Finding(kind="lost_demand", subject_type="variant", subject_id=f"{key}#cart",
                               product_id=pid, metrics=m, evidence_n=r.n, confidence=r.confidence,
                               p_value=r.p_value, material=r.material, direction="high"))
    return out, readiness(ds, settings)


def readiness(ds: Dataset, settings: Settings) -> list[Readiness]:
    c: dict = {}
    for s in ds.sessions:
        if s.get("sold_out_size") and s.get("product_id"):
            k = (s["product_id"], norm_size(s["sold_out_size"]))
            c[k] = c.get(k, 0) + 1
    return [Readiness("lost_demand", max(c.values(), default=0), settings.min_sessions_lost, "size_checks",
                      "sessions that met a sold-out size on one product")]

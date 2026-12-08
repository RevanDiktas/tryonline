"""
funnel_leak: a device / source / OS / browser where sessions convert less than the rest of the
traffic looking at the same products.

Outcome: purchase per widget session. Strata: product x the other dimension (device when
testing source, source when testing device), so a device that mostly browses cheap-converting
products is not called a leak. One-sided (only leaks). The step that leaks most (add to cart,
cart accepted, checkout) is reported so the action can say where to look.
"""
from __future__ import annotations

import numpy as np

from app.services.intelligence.config import Settings
from app.services.intelligence.data import Dataset
from app.services.intelligence.signals.base import Finding, Readiness
from app.services.intelligence.stats import family_counts, run_family

# Funnel materiality is lower than for return rates: a 10% conversion loss on the device most
# shoppers use is a large amount of money. Business threshold, not a significance level.
MATERIAL_ABS = 0.01
MATERIAL_REL = 0.10


def _steps(ss: list[dict]) -> dict:
    n = len(ss)
    atc = sum(1 for s in ss if s.get("added_to_cart"))
    fail = sum(1 for s in ss if s.get("cart_fail"))
    ok = atc - fail
    buy = sum(1 for s in ss if s.get("purchased"))
    return {"sessions": n, "add_to_cart_rate": atc / n if n else 0.0,
            "cart_fail_rate": fail / atc if atc else 0.0,
            "purchase_after_cart": buy / ok if ok else 0.0, "conversion": buy / n if n else 0.0}


def detect(ds: Dataset, settings: Settings) -> tuple[list[Finding], list[Readiness]]:
    ss = [s for s in ds.sessions if s.get("product_id")]
    out: list[Finding] = []
    if not ss:
        return out, readiness(ds, settings)
    y = np.array([float(bool(s.get("purchased"))) for s in ss])
    dims = {
        "device": ("device_class", "source"),
        "source": ("source", "device_class"),
        "os": ("os", "device_class"),
        "browser": ("browser", "device_class"),
    }
    for name, (col, other) in dims.items():
        subj = [f"{name}={s[col]}" if s.get(col) else None for s in ss]
        if len({x for x in subj if x}) < 2:
            continue
        strata = [f"{s['product_id']}|{s.get(other)}" for s in ss]
        tests = run_family(family_counts(subj, strata, y), "less", settings, settings.min_sessions_funnel, 5.0,
                           abs_min=MATERIAL_ABS, rel_min=MATERIAL_REL)
        for key, r in tests.items():
            val = key.split("=", 1)[1]
            mine = [s for s in ss if s.get(col) == val]
            rest = [s for s in ss if s.get(col) != val]
            a, b = _steps(mine), _steps(rest)
            ratios = {
                "add_to_cart": a["add_to_cart_rate"] / b["add_to_cart_rate"] if b["add_to_cart_rate"] else 1.0,
                "cart_accepted": (1 - a["cart_fail_rate"]) / (1 - b["cart_fail_rate"]) if b["cart_fail_rate"] < 1 else 1.0,
                "checkout": a["purchase_after_cart"] / b["purchase_after_cart"] if b["purchase_after_cart"] else 1.0,
            }
            worst = min(ratios, key=ratios.get)
            lost = max(0.0, (r.p0 - r.rate_shrunk) * r.n)
            prices = [ds.price(s["product_id"]) for s in mine[:2000]]
            m = r.as_metrics()
            m.update({"dimension": name, "value": val, "steps": a, "rest_steps": b,
                      "step_ratios": {k: round(v, 4) for k, v in ratios.items()}, "worst_step": worst,
                      "lost_orders": round(lost, 2), "lost_orders_per_30d": round(ds.per_30d(lost), 2),
                      "avg_unit_price_eur": round(float(np.mean(prices)) if prices else 0.0, 2)})
            out.append(Finding(kind="funnel_leak", subject_type="device" if name == "device" else "segment",
                               subject_id=key, metrics=m, evidence_n=r.n, confidence=r.confidence,
                               p_value=r.p_value, material=r.material, direction="low"))
    return out, readiness(ds, settings)


def readiness(ds: Dataset, settings: Settings) -> list[Readiness]:
    # A comparison needs two groups: the evidence is the second-largest device's sessions.
    devices: dict = {}
    for s in ds.sessions:
        if s.get("product_id"):
            devices[s.get("device_class")] = devices.get(s.get("device_class"), 0) + 1
    second = sorted(devices.values(), reverse=True)[1] if len(devices) > 1 else 0
    return [Readiness("funnel_leak", second, settings.min_sessions_funnel, "visits",
                      "widget visits on the second most used device")]

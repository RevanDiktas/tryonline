"""
style_shift: a colour family, pattern or category whose share of demand moved between the
first and second half of the window.

Demand = widget sessions (product views with intent) when there are enough, else order lines.
Only products present in both halves count, so a launch or a delisting is not read as taste.
A share is driven by a handful of products, so a shift must also be broad: at least two of the
value's products, and two thirds of them, must move the same way. Test: minimum effect, H0 "the
share moved by less than the materiality bar" (normal approximation).
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict

from scipy import stats as st

from app.services.intelligence.config import Settings
from app.services.intelligence.data import Dataset
from app.services.intelligence.signals.base import Finding, Readiness

ATTRS = ("colour_family", "pattern", "category")


def detect(ds: Dataset, settings: Settings) -> tuple[list[Finding], list[Readiness]]:
    mid, basis, early, late, both, n1, n2 = _halves(ds, settings)
    out: list[Finding] = []
    readiness_ = readiness(ds, settings)
    if min(n1, n2) < settings.min_sessions_style:
        return out, readiness_
    for attr in ATTRS:
        groups = defaultdict(list)
        for p in both:
            v = (ds.products[p] or {}).get(attr)
            if v:
                groups[v].append(p)
        if len(groups) < 2:
            continue
        for val, ps in groups.items():
            x1 = sum(early[p] for p in ps); x2 = sum(late[p] for p in ps)
            s1, s2 = x1 / n1, x2 / n2
            d = s2 - s1
            rel = d / s1 if s1 > 0 else math.inf
            se_ = math.sqrt(max(s1 * (1 - s1) / n1 + s2 * (1 - s2) / n2, 1e-12))
            # Minimum-effect test, H0: |change| <= the materiality bar (iteration 6: in small
            # brands null shifts of 0.045 cleared a 0.04 bar while "is it non-zero?" was easy).
            pval = float(st.norm.sf((abs(s2 - s1) - settings.material_style_share) / se_))
            moved = [(late[p] / n2) - (early[p] / n1) for p in ps]
            same = sum(1 for m in moved if (m > 0) == (d > 0))
            broad = len(ps) >= 2 and same >= math.ceil(2 * len(ps) / 3)
            se = math.sqrt(max(s1 * (1 - s1) / n1 + s2 * (1 - s2) / n2, 1e-12))
            conf = float(st.norm.sf((settings.material_style_share / 2 - abs(d)) / se))
            material = abs(d) >= settings.material_style_share and abs(rel) >= settings.material_style_rel and broad
            f = Finding(kind="style_shift", subject_type="brand", subject_id=f"{attr}={val}",
                        metrics={"attribute": attr, "value": val, "share_before": round(s1, 4),
                                 "share_after": round(s2, 4), "change": round(d, 4),
                                 "change_rel": round(rel, 4) if math.isfinite(rel) else None,
                                 "products": len(ps), "products_moving_same_way": same, "basis": basis,
                                 "n_before": n1, "n_after": n2, "split_at": mid.date().isoformat(),
                                 "product_ids": sorted(ps),
                                 "units_per_30d": round(ds.per_30d(sum(1 for l in ds.web_lines
                                                                       if l["product_id"] in ps)), 2),
                                 "brand_units_per_30d": round(ds.per_30d(len(ds.web_lines)), 2),
                                 "change_se": round(se_, 6),
                                 "p_value": pval},
                        evidence_n=n1 + n2, confidence=conf, p_value=pval, material=material,
                        direction="rising" if d > 0 else "falling")
            if not broad and abs(d) >= settings.material_style_share:
                f.reject_reason = "carried by too few products"
            out.append(f)
    return out, readiness_


def _halves(ds: Dataset, settings: Settings):
    mid = ds.window_start + (ds.window_end - ds.window_start) / 2
    events = [(s["created_at"], s["product_id"]) for s in ds.sessions if s.get("product_id") and s.get("created_at")]
    basis = "sessions"
    if len(events) < 2 * settings.min_sessions_style:
        events = [(l["ordered_at"], l["product_id"]) for l in ds.web_lines]
        basis = "order_lines"
    early = Counter(p for t, p in events if t < mid)
    late = Counter(p for t, p in events if t >= mid)
    both = {p for p in early if late.get(p)} & set(ds.products)
    n1 = sum(early[p] for p in both)
    n2 = sum(late[p] for p in both)
    return mid, basis, early, late, both, n1, n2


def readiness(ds: Dataset, settings: Settings) -> list[Readiness]:
    *_, n1, n2 = _halves(ds, settings)
    return [Readiness("style_shift", min(n1, n2), settings.min_sessions_style, "sessions",
                      "product views in each half of the period")]

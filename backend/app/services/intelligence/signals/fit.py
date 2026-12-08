"""
fit_drift and chart_mismatch: a size, or a whole product, that fits differently from its label.

Evidence per product x size: lines returned as SIZE_TOO_SMALL / SIZE_TOO_LARGE, compared with
the same size on every OTHER product in the same region (strata = size x region; sizes differ
naturally: an XS is rarely too large). Corroboration: among lines with a recommendation, the
share bought a size above (below) what was recommended.

Classification, the part that keeps "one size is cut small" apart from "the chart is off":
  chart_mismatch  the product-level test is significant AND the effect is still there after
                  the worst size is removed (p < 0.05, one-sided, at least half the material
                  lift). Per-size findings of that product are absorbed into it.
  fit_drift       a single size stands out (product x size test) and the product does not
                  qualify as a chart problem.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from app.services.intelligence.config import Settings
from app.services.intelligence.data import Dataset, RETURN_SIZE_LARGE, RETURN_SIZE_SMALL, size_sort_key
from app.services.intelligence.signals.base import Finding, Readiness, line_key, size_returned
from app.services.intelligence.stats import family_counts, row_expected, run_family

DIRS = {"small": RETURN_SIZE_SMALL, "large": RETURN_SIZE_LARGE}


def _size_shift_share(lines: list[dict], up: bool) -> tuple[int, int]:
    n = x = 0
    for l in lines:
        r, b = l.get("size_recommended"), l.get("size_bought")
        if not r or not b:
            continue
        n += 1
        d = size_sort_key(b)[1] - size_sort_key(r)[1]
        x += int(d > 0) if up else int(d < 0)
    return x, n


def detect(ds: Dataset, settings: Settings) -> tuple[list[Finding], list[Readiness]]:
    lines = _fit_lines(ds, settings)
    by_variant = defaultdict(list)
    by_product = defaultdict(list)
    for l in lines:
        by_variant[f"{l['product_id']}:{l['size_bought']}"].append(l)
        by_product[l["product_id"]].append(l)
    out: list[Finding] = []
    if not lines:
        return out, readiness(ds, settings)
    variants = [f"{l['product_id']}:{l['size_bought']}" for l in lines]
    strata_vs = [f"{l['size_bought']}|{l.get('country')}" for l in lines]
    products = [l["product_id"] for l in lines]

    for direction, reason in DIRS.items():
        y = np.array([size_returned(l, reason) for l in lines], float)
        v_tests = run_family(family_counts(variants, strata_vs, y), "greater", settings, settings.min_lines_fit, 2.0)
        p_tests = run_family(family_counts(products, strata_vs, y), "greater", settings, settings.min_lines_return, 3.0)
        v_exp = row_expected(variants, strata_vs, y)
        p_exp = row_expected(products, strata_vs, y)
        v_obs: dict = {}; p_obs: dict = {}
        for i, l in enumerate(lines):
            v_obs.setdefault(variants[i], {})[line_key(l)] = (float(y[i]), float(v_exp[i]))
            p_obs.setdefault(products[i], {})[line_key(l)] = (float(y[i]), float(p_exp[i]))

        chart_products = set()
        for pid, r in p_tests.items():
            # Does the effect survive without the worst size?
            vs = sorted({l["size_bought"] for l in by_product[pid]}, key=size_sort_key)
            excess = {s: v_tests[f"{pid}:{s}"].x - v_tests[f"{pid}:{s}"].expected
                      for s in vs if f"{pid}:{s}" in v_tests}
            worst = max(excess, key=excess.get) if excess else None
            keep = [i for i, l in enumerate(lines) if l["product_id"] != pid or l["size_bought"] != worst]
            sub = run_family(
                family_counts([products[i] for i in keep], [strata_vs[i] for i in keep], y[keep]),
                "greater", settings, settings.min_lines_fit, 2.0)
            rest = sub.get(pid)
            spread = bool(rest is not None and rest.p_value < 0.05
                          and rest.effect_abs >= settings.material_abs_rate / 2)
            # How many tested sizes point the same way (rate above expectation)?
            same_way = sum(1 for s in vs if f"{pid}:{s}" in v_tests and excess.get(s, 0) > 0)
            tested = sum(1 for s in vs if f"{pid}:{s}" in v_tests)
            up_x, up_n = _size_shift_share(by_product[pid], up=(direction == "small"))
            m = r.as_metrics()
            m.update({"direction": direction, "reason": reason, "worst_size": worst,
                      "without_worst_size": rest.as_metrics() if rest else None,
                      "sizes_same_direction": same_way, "sizes_tested": tested,
                      "shoppers_sized_away": up_x, "shoppers_with_recommendation": up_n,
                      "lines_per_30d": round(ds.per_30d(len(by_product[pid])), 2),
                      "unit_price_eur": round(ds.price(pid), 2)})
            f = Finding(kind="chart_mismatch", subject_type="product", subject_id=pid, product_id=pid,
                        metrics=m, evidence_n=r.n, confidence=r.confidence, p_value=r.p_value,
                        material=r.material and spread, direction=direction,
                        internal={"line_ids": set(p_obs.get(pid, {})), "line_obs": p_obs.get(pid, {})})
            if r.material and not spread:
                f.reject_reason = "effect sits in one size (see fit_drift)"
            if f.material:
                chart_products.add(pid)
            out.append(f)

        for key, r in v_tests.items():
            pid, size = key.split(":", 1)
            up_x, up_n = _size_shift_share(by_variant[key], up=(direction == "small"))
            m = r.as_metrics()
            m.update({"direction": direction, "reason": reason, "size": size,
                      "shoppers_sized_away": up_x, "shoppers_with_recommendation": up_n,
                      "lines_per_30d": round(ds.per_30d(len(by_variant[key])), 2),
                      "unit_price_eur": round(ds.price(pid), 2)})
            f = Finding(kind="fit_drift", subject_type="variant", subject_id=key, product_id=pid,
                        metrics=m, evidence_n=r.n, confidence=r.confidence, p_value=r.p_value,
                        material=r.material, direction=direction,
                        internal={"line_ids": set(v_obs.get(key, {})), "line_obs": v_obs.get(key, {})})
            if pid in chart_products:
                f.material = False
                f.reject_reason = "absorbed by chart_mismatch on the product"
            out.append(f)
    return out, readiness(ds, settings)


def _fit_lines(ds: Dataset, settings: Settings) -> list[dict]:
    # Bracketed orders send the extra size back by design: not evidence about the fit.
    return [l for l in ds.mature_lines(settings.return_maturity_days)
            if l.get("size_bought") and not l.get("is_bracketed")]


def readiness(ds: Dataset, settings: Settings) -> list[Readiness]:
    lines = _fit_lines(ds, settings)
    v: dict = {}; p: dict = {}
    for l in lines:
        k = f"{l['product_id']}:{l['size_bought']}"
        v[k] = v.get(k, 0) + 1
        p[l["product_id"]] = p.get(l["product_id"], 0) + 1
    note = "" if any(l.get("return_reason") for l in lines) else "no line-level return reasons yet (returns/* webhooks)"
    return [Readiness("fit_drift", max(v.values(), default=0), settings.min_lines_fit, "orders_with_size", note),
            Readiness("chart_mismatch", max(p.values(), default=0), settings.min_lines_return, "orders_with_size", note)]
